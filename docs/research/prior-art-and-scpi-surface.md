# Siglent SDS2354X HD: prior art and remote-control surface

Research date: 2026-12-07. Target: SDS2354X HD (SDS2000X HD series, 350 MHz, 4 ch, 12-bit), USB (USBTMC) first, LAN later.

Conventions in this file:

- Every substantive claim carries a URL. "Guide EN11D" and "Guide EN11G" are defined in section 1.1.
- **UNVERIFIED** marks anything not confirmed from a primary source for this exact instrument. Most USB/firmware quirks come from *other* Siglent models and are flagged as such.
- "Primary source" = Siglent documents or the actual source code of a project. Forum/issue threads are secondary.
- No hardware was touched. Nothing here was tested against a real SDS2354X HD.

---

## 0. Executive summary

1. The official command reference is the "SDS Series Programming Guide". Rev **EN11D** (Feb 2023, 757 pp) and rev **EN11G** (undated, 855 pp, hosted as the SDS5000X guide) both list SDS2000X HD as supported. EN11G is newer and corrects the waveform time formula and adds `:WAVeform:BYTeorder`, `:COUNter`, `:DISPlay:HIDemenu`, `PRINt? <type>,<format>`. Use EN11G as the primary reference, EN11D as a cross-check.
2. The SDS2000X HD speaks the new "E11" tree-style SCPI (`:CHANnel1:SCALe`, `:WAVeform:DATA?`), not the legacy `C1:VDIV` dialect used by SDS1000X-E / old SDS2000X. ngscopeclient's driver treats it as `PROTOCOL_E11`.
3. Best code references: **ngscopeclient/scopehal** (BSD-3-Clause, the only one with real SDS2000X HD experience and documented firmware quirks) and the Siglent guide itself. The Siglent MCP servers that exist are TypeScript or target other models; none targets SDS2000X HD over USB.
4. macOS USB stack: **pyvisa + pyvisa-py + pyusb + libusb** (all permissive licences) or **direct pyusb** with a small USBTMC layer. There is no kernel USBTMC driver on macOS, so libusb talks to the device directly. Known macOS gotchas: libusb must be findable by pyusb on Apple Silicon, and USBTMC through a USB hub has failed for other users.
5. Surprises worth knowing before writing code:
   - **Tektronix emulation mode** exists in Utility > I/O > Emulation; if it is ever switched on, the SCPI dialect changes.
   - The **built-in function generator is hardware that is licence-gated** (option `SDS2000HD-FG`), not free. `*OPT?` (undocumented) lists installed options.
   - **Self-calibration over SCPI exists** (`:SYSTem:SELFCal`) but the manual requires 30 min warm-up and all inputs disconnected, and the scope ignores all input until it finishes.
   - **Programming guide discrepancy on 12-bit sample alignment** (section 2.3): guide text says "left aligned, low bits zero-filled" but its own Python example treats 12-bit codes as right-aligned. Must be settled on hardware.
   - The 3 V / 1 kHz probe-compensation output has **no published amplitude tolerance**, so it is a consistency reference, not an absolute one.

---

## 1. Official documentation

### 1.1 Programming guide revisions

| Short name | Document | URL | Notes |
|---|---|---|---|
| Guide EN11D | SDS Series Programming Guide EN11D, Feb 2023, 757 pp | https://siglentna.com/wp-content/uploads/dlm_uploads/2023/04/SDS-Series_ProgrammingGuide_EN11D.pdf | "Support for SDS2000X HD" first added in E11C; HD needs firmware 1.2.0.2 or later (Version Declaration and Supported Models pages) |
| Guide EN11G | SDS Series Programming Guide EN11G, 855 pp (file is named for SDS5000X but covers all models) | https://www.int.siglent.com/u_file/document/SDS5000X_ProgrammingGuide_EN11G.pdf | Supported-models table lists SDS2000X HD "1.2.0.2 and later" |
| (other) | SDS3000X HD guide EN11F | https://www.int.siglent.com/u_file/document/SDS3000X%20HD_ProgrammingGuide_EN11F.pdf | Same family guide, E11F |
| (other) | SDS_ProgrammingGuide_CN11G (Chinese, 495 pp) | https://www.siglent.com/wp-content/uploads/2024/12/SDS_ProgrammingGuide_CN11G.pdf | Not reviewed in detail |

- There is **no SDS2000X HD-specific programming guide**; the shared "SDS Series" guide is the reference. Search found none (UNVERIFIED that none exists on Siglent's own download pages).
- Whether a revision newer than EN11G exists is **UNVERIFIED**.
- Siglent's remote-control interfaces per the user manual: web server, NI-VISA, Telnet, raw socket. USB device port and LAN port both usable. https://www.siglent.com/wp-content/uploads/2024/08/SDS2000X_HD_UserManual_EN01A.pdf (chapter 33, "Remote Control").
- Transport details in the guide: Telnet on **port 5024** (prompt `SCPI>`), raw socket on **port 5025**, commands terminated with `\n`. Guide EN11D, "Remote Control" pages 11-13. Note: the guide says "Using SCPI with Sockets ... to control the SDS2000X Plus series"; applicability of 5024/5025 to the HD is plausible (ngscopeclient and other projects use 5025 on HD models) but not stated by Siglent for HD specifically.

### 1.2 What the guide does and does not define

Subsystems listed in Guide EN11D (page 17, "Commands & Queries"): Common (*), Root (:), ACQuire, CHANnel, CURSor, DECode, DIGital [Option], DISPlay, DVM, FUNCtion, HISTORy, MEASure, MEMory, MTEst, RECall, REF, SAVE, SYSTem, TIMebase, TRIGger, WAVeform, WGEN. In addition: SEARch (34 commands). Guide EN11G adds a `COUNter` subsystem (14 commands) and multiple-cursor groups.

Documented as present (counted by me from the guide text, EN11D): ACQuire 13, CHANnel 1 + 13 per-channel, CURSor 15 (EN11G: 58), DECode ~89, DIGital 14, DISPlay 12 (EN11G 15), DVM 7, FUNCtion 2 + 36, HISTORy 6, MEASure 24 (EN11G 38), MEMory 9, MTEst 13, RECall 4, REF 6, SAVE 7, SEARch 34, SYSTem 24, TIMebase 7, TRIGger ~244, WAVeform 9 (EN11G 10).

**Not in the guide at all** (checked by text search of EN11D and EN11G): `*OPT?`, `*CLS`, `*ESR?`, `*STB?`, `*TST?`, `*CAL?`, `SYSTem:ERRor?`. The only IEEE 488.2 commands documented are `*IDN?`, `*OPC?`, `*RST`. Whether the others work on the HD is **UNVERIFIED** (very likely standard IEEE 488.2 support, but undocumented). No `:SYSTem:ERRor?` queue is documented, so error detection may need other means (e.g. query-after-set readback, timeouts).

Also absent from the guide (feature exists on the scope, no documented SCPI): Bode plot, power analysis, histogram (the datasheet lists them: https://www.electrokit.com/upload/product/41019/41019447/SDS2000X%20HD_Datasheet_EN01A-6.pdf). Whether hidden/undocumented commands exist is **UNVERIFIED**.

### 1.3 Common and root commands

- `*IDN?` -> `Siglent Technologies,<model>,<serial>,<firmware>` (serial = 14 chars). Guide EN11D p.18. Example in the guide is an SDS5104X: `Siglent Technologies,SDS5104X,<serial>,4.6.0.8.7R1`.
  - Real SDS2000X HD / 3000X HD firmware strings seen in an ngscopeclient log have **seven dotted fields**, e.g. `2.5.0.1.2.3.1` for an SDS2504X HD running firmware 1.2.3.1 (first three fields = bootloader/FPGA-style prefix, last four = firmware). https://github.com/ngscopeclient/scopehal/issues/1016 and the parser at https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp (`ParseFirmwareVersion`).
  - The exact string for the SDS2354X HD is **UNVERIFIED** until read from hardware.
- `*OPC?` returns 1 when pending operations finish; "the interface hangs until this query returns". Guide EN11D p.19.
- `*RST` = factory default (same as front-panel Default). Guide EN11D p.20. Treat as destructive for a function-check workflow (it discards user setup).
- `*OPT?` is **undocumented** but works on E11-protocol models and returns a comma-separated list of installed options. ngscopeclient comment: "Available options for SDS2000X HD are : FG,FlexRay,CANFD,I2S,1553B,PA,SENT,Manch,ARINC". https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp (`DetectOptions`). Firmware-dependence on the HD is **UNVERIFIED**.
- `:AUToset` (not recommended below 100 Hz). `:PRINt? <BMP|PNG>[,<NORMal|INVerted>]` screen capture (inverted option only in EN11G; E11E notes "PRINt supports inverted images"). `:FORMat:DATA <SINGle|DOUBle|CUSTom>[,<digits>]` sets numeric precision of returned values (default 3 digits). Guide EN11D p.22-23, EN11G p.33-34.

### 1.4 Key commands per subsystem

All from Guide EN11D unless stated (page numbers are the guide's footer numbers).

**ACQuire.** `:ACQuire:AMODe`, `:CSWeep`, `:INTerpolation`, `:MMANagement <AUTO|FMDepth|FSRate>` (Fixed Memory Depth / Fixed Sample Rate, firmware 1.2.0.0+ per HD release notes), `:MODE`, `:TYPE <NORMal|PEAK|AVERage|ERES>`, `:MDEPth`, `:SRATe?`, `:POINts?` (NR3, e.g. `1.25E+08`), `:NUMAcq?`, `:SEQuence <ON|OFF>` and `:SEQuence:COUNt`. `:ACQuire:RESolution <8Bits|10Bits>` is documented **for SDS2000X Plus only**; HD is natively 12-bit.

**CHANnel<n>.** `:SWITch <ON|OFF>`, `:COUPling <DC|AC|GND>`, `:IMPedance <ONEMeg|FIFTy>` (50 ohm limits scale to under 1 V/div), `:SCALe`, `:OFFSet`, `:PROBe <DEFault|VALue>,<ratio>`, `:BWLimit <FULL|20M|200M>`, `:INVert`, `:SKEW`, `:UNIT`, `:LABel`, `:VISible`. `:CHANnel<n>:SCALe?` returns the value multiplied by probe attenuation. Guide EN11D p.40-50. Valid scale and offset ranges depend on model; the guide defers to the datasheet.

**TIMebase.** `:TIMebase:SCALe`, `:DELay`, `:REFerence`, `:WINDow`, `:WINDow:SCALe`, `:WINDow:DELay`.

**TRIGger.** `:TRIGger:RUN`, `:STOP`, `:MODE <SINGle|NORMal|AUTO|FTRIG>`, `:STATus? -> {Arm|Ready|Auto|Trig'd|Stop|Roll}` (ngscopeclient also treats `FStop` as a stop state), `:TYPE`, `:FREQuency?` (hardware frequency counter in Hz; 3 digits default, up to 7 via `:FORMat:DATA CUSTom,7`). Edge/slope/pulse/video/window/interval/runt/dropout/pattern/qualified/delay/NthEdge/setup-hold and serial triggers (UART, SPI, I2C, CAN, LIN, CAN FD, FlexRay, I2S, 1553B, SENT, Manchester, A429). Guide EN11D p.397-402.

**WAVeform.** See section 2.

**MEASure.** `:MEASure:MODE <SIMPle|ADVanced>`, `:MEASure:SIMPle:SOURce`, `:MEASure:SIMPle:ITEM <item>,<ON|OFF>`, `:MEASure:SIMPle:VALue? <item|ALL>`. Items (EN11D p.278-280): PKPK, MAX, MIN, AMPL, TOP, BASE, MEAN, CMEAN, STDEV, VSTD, RMS, CRMS, MEDIAN, OVSN, FPRE, OVSP, RPRE, PER, FREQ, TMAX, TMIN, PWID, NWID, DUTY, NDUTY, WID, NBWID, DELAY, TIMEL, RISE, FALL, RISE20T80, FALL80T20, CCJ, PAREA, NAREA, AREA, ABSAREA, CYCLES, REDGES, FEDGES, EDGES, PPULSES, NPULSES, PACArea, NACArea, ACArea, ABSACArea (and ALL for queries). Source `{C<x>|Z<x>|F<x>|D<m>|ZD<m>|REFA..REFD}`. Advanced mode: `:MEASure:ADVanced:P<n>:*` with statistics and histogram. Threshold: `:MEASure:THReshold:*`.

**DVM.** `:DVM <ON|OFF>`, `:DVM:SOURce C<x>`, `:DVM:MODE <DCavg|DCRMs|ACRMs|PKPK|AMPLitude>`, `:DVM:ARANge`, `:DVM:HOLD`, `:DVM:ALARm`, `:DVM:CURRent?` ("displayed 3-digit DVM value"). EN11D p.200-207. Datasheet: DVM gate 20 ms, sources CH1-CH4.

**COUNter (EN11G only; HD firmware 1.2.3.1 release notes say "added commands for counter").** `:COUNter <ON|OFF>`, `:COUNter:CURRent?` (7-digit frequency; use `:FORMat:DATA` for more digits), `:LEVel`, `:MODE`, `:SOURce`, `:STATistics`, `:STATistics:VALue?`, `:TOTalizer:*`. EN11G p.63-65; firmware record https://siglentna.com/download/31435. Datasheet: frequency resolution 7 digits, totalizer, sources CH1-CH4. Availability on firmware older than 1.2.3.1 is **UNVERIFIED**; `:TRIGger:FREQuency?` is the older route.

**CURSor / DECode / SEARch / HISTORy / MTESt / MEMory / REF / FUNCtion (math).** Present as listed in 1.2; math is `:FUNCtion<n>:*` (operators including FFT, filter, integrate, etc.; guide version E11B renamed integrate gating to `:FUNCtion<n>:INTegrate:GATE`). FFT result tables: `:FUNCtion<n>:FFT:SEARch:RESult`. Decode: `:DECode:BUS<n>:*` per protocol plus `:DECode:BUS<n>:RESult?`.

**DISPlay.** `:DISPlay:TYPE`, `:GRATicule`, `:INTensity`, `:PERSistence`, `:MENU <EMBedded|FLOating>` and `:DISPlay:MENU:HIDE`/`:DISPlay:HIDemenu` (EN11E/G) to hide the menu before a screenshot.

**SAVE / RECall.** `:SAVE:IMAGe "<path>",<BMP|JPG|PNG>,<ON|OFF invert>` saves a screenshot to local, net storage or U-disk (path prefixes `local/`, `net_storage/`, `U-disk0/`); EN11G adds an optional `{MON|MOFF}`. `:SAVE:BINary`, `:SAVE:CSV`, `:SAVE:MATLab`, `:SAVE:SETup`, `:SAVE:DEFault`, `:SAVE:REFerence`. `:RECall:SETup`, `:RECall:FDEFault`, `:RECall:REFerence`, `:RECall:SERase`. Guide EN11D p.296-300 and EN11G.

**SYSTem.** `:SYSTem:REMote <ON|OFF>` locks touch screen, front panel and peripherals and shows a remote prompt. `:SYSTem:REBoot`, `:SYSTem:SHUTdown`, `:SYSTem:SELFCal`, `:SYSTem:PON`, `:SYSTem:DATE|TIME|CLOCk`, `:SYSTem:COMMunicate:LAN:{IPADdress,GATeway,SMASk,MAC,TYPE}`, `:SYSTem:COMMunicate:VNCPort`, `:SYSTem:NSTorage:*` (network storage), `:SYSTem:EDUMode`, `:SYSTem:TOUCh`, `:SYSTem:LANGuage`, `:SYSTem:MENU`, `:SYSTem:SSAVer`, `:SYSTem:BUZZer`. EN11D p.384-387. Destructive/disruptive ones for a safe MCP server: REBoot, SHUTdown, SELFCal, LAN settings, `*RST`, RECall:FDEFault, RECall:SERase.

**WGEN (built-in or SAG1021I generator).** "When the oscilloscope supports the function generator module (built-in waveform generator or SAG1021I) and is licensed (Option FG)" the WGEN commands apply; they use the **SDG-series syntax** (`<channel>:ARbWaVe`, `BaSic_WaVe`, `OUTPut`, `SToreList`, `SYNC`, `VOLTPRT` with `C1` as the only channel), not the tree style. Guide EN11D p.681-682 refers to the SDG programming guide for details. Table of subcommands: ARbWaVe, BaSic_WaVe, OUTPut, SToreList, SYNC, VOLTPRT. Details of the exact SDG syntax on the HD are **UNVERIFIED** (SDG guide not read).

### 1.5 Legacy "old" command set vs the new one

- Guide EN11D "Version E11A at Introduction": the guide "redefines the instruction format of each group according to the SCPI specifications and adopts tree-style management. However, not all series models support these instructions". Supported models and minimum firmware are in the "Supported Models" table: SDS5000X 0.9.0, SDS2000X Plus 1.3.5R3, SDS6000 Pro/A 1.1.7.0, SHS800X/1000X 1.1.9, **SDS2000X HD 1.2.0.2**, SDS6000L 1.0.1.0 (EN11G adds SDS1000X HD 1.1.0.2, SDS7000A 1.0.7.0, SDS800X HD 1.1.3.1, SDS3000X HD 1.0.3.0).
- The legacy dialect (`C1:VDIV`, `TRMD`, `WF? DAT2`, `CHDR`) belongs to older models (SDS1000X-E, SDS2000X, SDS1000X+) and is documented in the old PG01-E02D guide: https://www.int.siglent.com/u_file/document/SDS1000%20Series&SDS2000X&SDS2000X-E_ProgrammingGuide_PG01-E02D.pdf. ngscopeclient's driver names the two families `PROTOCOL_ESERIES`/`PROTOCOL_SPO` (legacy) and `PROTOCOL_E11` (tree style) and assigns SDS2000X HD to `PROTOCOL_E11`. https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp
- Even in E11 mode the same driver sends `CHDR SHORT` at startup (a legacy command). Whether the HD accepts the legacy dialect as an alias is **UNVERIFIED**; do not rely on it. Use only tree-style commands.
- **Tektronix emulation:** the user manual states that with "Emulation" set to "Tektronix" (Utility > I/O > Emulation) "the SCPI command set of the instrument is changed to be compatible with Tek". A server should read the emulation setting (or at minimum check that `*IDN?` and a tree-style query behave) and refuse to run if it is not Siglent mode. https://www.siglent.com/wp-content/uploads/2024/08/SDS2000X_HD_UserManual_EN01A.pdf (section 32.5.5). Whether there is a SCPI query for this setting is **UNVERIFIED**.

---

## 2. Waveform download procedure (the important one)

Sources: Guide EN11D pp.663-678 and 742-755; Guide EN11G pp.746-763; ngscopeclient driver.

### 2.1 Recommended sequence

```
:TRIGger:STOP                      (freeze a frame; do not read while running)
:WAVeform:SOURce C1                (C<n> analog, F<x> math, D<d> digital)
:WAVeform:WIDTh WORD               (HD: 12-bit data needs WORD; BYTE = 8-bit, faster)
:WAVeform:STARt 0
:WAVeform:PREamble?                -> binary block, 346-byte WAVEDESC
:ACQuire:POINts?                   -> total points on screen (NR3)
:WAVeform:MAXPoint?                -> max points per transfer ("piece")
:WAVeform:POINt <n>                (optional: points per piece)
loop: :WAVeform:STARt <k*piece>  ->  :WAVeform:DATA?  -> binary block
```

- Guide's own Python example sets `STARt 0`, `SOURce`, reads `PREamble?`, compares `ACQuire:POINts?` with `WAVeform:MAXPoint?`, sets `WAVeform:POINt` to MAXPoint if larger, switches to `WORD` when `adc_bit > 8`, then loops over `ceil(points/maxpoint)` pieces, each `STARt` then `WAV:DATA?`. It also sets pyvisa `timeout = 30000` ms and `chunk_size = 20 MiB`. Guide EN11D p.743-744.
- Block format: IEEE 488.2 definite-length block `#N<N digits><bytes>`. Guide EN11D says PREamble is `#9<9 digits>`; since E11D, **`WAVeform:DATA?` uses as many digits as the length needs instead of a fixed 9** (Version Declaration, EN11D p.3). Parse the header generically.
- The data block is followed by two trailing `0x0A 0x0A` bytes ("the last two bytes mean the end of data"). Guide EN11D p.674; ngscopeclient reads and checks them. https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp
- Digital channels: 1 bit per point, packed LSB-first, zero-padded to a byte. Guide EN11D p.677. (SDS2354X HD has no digital probe by default; the 16LA became a standard option in firmware 1.2.2.9 per the release record, but hardware (SPL2016 probe) is still needed.)
- Sequence mode: `:ACQuire:SEQuence ON`, `:WAVeform:SEQuence` selects frames; preamble offsets 144/148 give frames read/acquired. Not studied in detail.

### 2.2 Preamble (WAVEDESC) layout, offsets from first byte after the block header

From Guide EN11D pp.670-672 (table), cross-checked against ngscopeclient code.

| Offset | Type | Field |
|---|---|---|
| 0-15 | char[16] | Descriptor name, starts `WAVEDESC` |
| 16-31 | char[16] | Template name, starts `WAVEACE` |
| 32 | short | COMM_TYPE: 0 byte, 1 word |
| 34 | short | COMM_ORDER: 0 LSB, 1 MSB |
| 36 | long | wave_desc_length (346) |
| 48 | long | (guide: reserved) ngscopeclient reads this as trigger-time array length, `/16` = number of sequence frames. Treat as UNVERIFIED |
| 60 | long | WAVE_ARRAY_1, bytes transmitted |
| 76 | char[16] | Instrument name "Siglent SDS" |
| 116 | long | Wave array count (points in the array; per-frame when sequence on) |
| 132 | long | First point (= WAVeform:STARt) |
| 136 | long | Data interval (= WAVeform:INTerval) |
| 144 / 148 | long | read_frames / sum_frames (sequence) |
| 156 | float | Vertical gain: V/div **without probe attenuation** |
| 160 | float | Vertical offset **without probe attenuation** |
| 164 | float | code_per_div |
| 172 | short | Adc_bit |
| 174 | short | Frame index (sequence) |
| 176 | float | Horizontal interval = 1 / sample rate |
| 180 | double | Horizontal offset (trigger delay), seconds |
| 296-311 | struct | Timestamp (ngscopeclient: seconds as double at 296, minutes 304, hours 305, days 306, months 307, year uint16 at 308) |
| 324 | short | Timebase enum index (Table 2 in the guide, 200 ps/div ... 1000 s/div) |
| 326 | short | Vertical coupling 0 DC / 1 AC / 2 GND |
| 328 | float | Probe attenuation |
| 332 | short | Fixed vertical gain enum |
| 334 | short | BW limit 0 off / 1 20 MHz / 2 200 MHz |
| 344 | short | Wave source 0 = C1 ... 7 = C8 |

Everything else is "Reserved". Byte order of the descriptor is little-endian in the guide's Python (`struct.unpack('i'...)`).

### 2.3 Converting codes to volts and time, with an open discrepancy

- Voltage (guide): `V = code * (vdiv / code_per_div) - voffset`, where `vdiv` and `voffset` are the preamble values at offsets 156/160 and the guide's Python additionally multiplies both by the probe attenuation (offset 328). Guide EN11D pp.675, 743-744. ngscopeclient does the same (`v_gain * probe`, `v_off * probe`).
- Guide Table 1 (EN11D p.675): for **SDS2000X HD**: `code_per_div = 480`, `center code = 2047`, `full code = 4096`. For SDS2000X Plus / SDS5000X: 30 / 127 / 256. The same rule: if the code is greater than the centre code, subtract the full code to obtain the signed value.
- 8-bit mode (`BYTE`): 8-bit signed samples, 30 codes/div on non-HD models. Whether the HD in BYTE mode uses 30 codes/div (or something else) is **UNVERIFIED**; ngscopeclient's HD driver always uses `codes_per_div = 30` and divides by 256 for `WORD` (i.e. it treats the 16-bit word as a left-aligned 8-bit-scale value). That implies 7680 word-codes per division = 480 x 16 for a 12-bit ADC left-aligned in 16 bits. https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp (`ProcessAnalogWaveform`).
- **DISCREPANCY (UNVERIFIED, must be measured):** the guide's text says word data "is left aligned, and the lower bit is zero filled" (EN11D p.675, EN11G p.758), but the guide's Python converts words by `if data > 2**(adc_bit-1) - 1: data -= 2**adc_bit`, which treats the word as a right-aligned `adc_bit`-wide value. ngscopeclient's behaviour matches the left-aligned reading. Resolve by capturing a known DC level and checking whether the low 4 bits of every word are zero.
- Byte order: EN11D says WORD transmits "the upper byte first" (EN11D p.669) while the guide's code and EN11G say LSB order (EN11G p.753: "transmission in LSB format"). EN11G adds `:WAVeform:BYTeorder <MSB|LSB>` "defaulting to LSB". EN11D contradicts itself. Default little-endian is what ngscopeclient and the guide's own Python assume. Whether HD firmware accepts `:WAVeform:BYTeorder` is **UNVERIFIED** (command is new in E11G).
- Time axis: Guide EN11G p.759: `t = delay - (timebase * grid / 2) + index * interval` with `grid = 10` for SDS2000X HD. Guide EN11D prints `-delay - (timebase*grid/2) * index * interval`, an evident typo (and its own examples disagree on the sign of delay). Use the EN11G form, then verify the sign of `delay` on hardware with a non-zero horizontal position.

### 2.4 Sizes, 8 vs 16 bit, chunking

- `:WAVeform:WIDTh BYTE` is 8-bit (faster, "higher refresh rate", per ngscopeclient comments) and `WORD` is 16-bit with 12 significant bits. Guide EN11D p.669: when the ADC is greater than 8 bit "it must use the command to set to WORD before transferring waveform data". ngscopeclient sets `WORD` for HD by default and offers an 8-bit option.
- `:WAVeform:MAXPoint?` gives the per-piece limit (guide example for SDS2000X Plus returns 10,000,000). The SDS2000X HD value is **UNVERIFIED**; an ngscopeclient trace from an SDS3000X HD showed a page size of 25,000,000 points.
- **Firmware quirks reported for the HD size header** (ngscopeclient, based on a 2000X HD at firmware 1.2.2.9):
  - Pre-production/older firmware reported the block length in samples instead of bytes; the driver applies a "size workaround" only for HD firmware 1.2.x with x < 3 (code in `SiglentSCPIOscilloscope.cpp` and https://github.com/ngscopeclient/scopehal/issues/1016). On 1.2.3.1 the same driver reports `m_requireSizeWorkaround = false`.
  - On HD firmware 1.2.3.1 "the reported page size value is now sometimes not honored by the device" - the driver re-paginates after the first page using the actual number of bytes received. https://github.com/ngscopeclient/scopehal/issues/1016 and the code comment "SDS2000X HD driver 1.2.3.1 does not always honor the returned GetMaxPoints()".
  - Practical rule for our server: never trust the announced page size; read each block using its own `#N...` length header and advance `STARt` by the number of points actually received.
- Stale-bytes protection: ngscopeclient discards bytes until it sees `#`, aborts and flushes if it never sees one in 20 bytes, and verifies the trailing `0A 0A`. Good practice to copy as a pattern.
- Time cost: ngscopeclient notes (SDS2000X Plus) 50M/100M-point records "need to be batched and will be horribly slow". Not measured on HD.
- Acquisition state: the guide gives no explicit "acquisition complete" signal. ngscopeclient uses `:TRIGger:STATus?` polling (`Arm|Ready` = running; `Stop`/`FStop` = stopped), and does `:TRIGger:STOP` then `:TRIGger:MODE SINGLE` to arm a single shot. It also sleeps 1 s after a forced trigger. https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp (`PollTrigger`, `StartSingleTrigger`, `ForceTrigger`).

### 2.5 Screenshot

- `:PRINt? BMP` or `:PRINt? PNG` (EN11G adds `,NORMal|INVerted`). The guide's Python example opens a VISA session, sets `chunk_size = 20 MiB`, writes `PRIN? BMP`, calls `read_raw()` and saves the bytes directly as `.bmp`. Guide EN11D p.755. This suggests the response is the raw image bytes (no `#N` header), but it is **UNVERIFIED** for the HD; another project's tests mention "BMP prefix skipping", i.e. a header may precede the data on some models.
- Image format handling: the format is not detected from the file extension in `:SAVE:IMAGe`. The web server also offers a screenshot.
- `:DISPlay:MENU:HIDE` / `:DISPlay:HIDemenu` hide pop-up menus before a capture (EN11E / EN11G).

### 2.6 Self-calibration, self-test, options, errors (documented surface)

- `:SYSTem:SELFCal` starts self-calibration; `:SYSTem:SELFCal?` returns `DOING` or `DONE`. Guide EN11D p.386. The guide states no preconditions.
- The user manual (section 32.7.3) states: operating temperature changes of more than 5 C warrant a recalibration; **warm up for more than 30 minutes**; **disconnect everything from all inputs**; the oscilloscope "will not respond to any operation until the self-cal is finished"; after completion the user touches the screen or presses a button to exit. https://www.siglent.com/wp-content/uploads/2024/08/SDS2000X_HD_UserManual_EN01A.pdf. Whether SCPI self-cal needs the final touch/button acknowledgement, whether it drops USB, and how long it takes are **UNVERIFIED**. A forum post about the SDS800X HD says on-screen prompts ask to disconnect USB/LAN too (https://eevblog.com/forum/testgear/siglent-sds800x-hd-12-bit-dsos-coming/msg5582881); applicability to SDS2000X HD is UNVERIFIED. Treat as dangerous: gate behind an explicit user confirmation and do not run unattended.
- "Quick Cal" (Utility > Maintenance > Quick Cal, default disabled) triggers an ADC calibration when ADC temperature changes by more than 3 C and "will interrupt the acquisition procedure"; changing vertical scale or interleaving mode triggers the same ADC calibration in the background always. User manual 32.7.3. Relevant for timing of automated sweeps: a vertical-scale change can briefly interrupt acquisition.
- Self-test: only a front-panel Screen, Keyboard and LED test exist (Utility > Menu > Maintenance > Self Test). No SCPI self-test (`*TST?`) is documented. User manual 32.7.2.
- Options: installed through Utility > Menu > Software Options with a licence key; un-activated options show "Temporary" and "can be tried up to 30 times". User manual p.286. Query: `*OPT?` (undocumented; see 1.3). No documented SCPI to install a licence.
- Error queue: none documented (see 1.2).

---

## 3. Existing open-source and public code

Licence column matters if code is ever copied. **GPL-3.0 items are flagged.**

| Project | URL | Licence | Language | Scope of use | Maturity / notes |
|---|---|---|---|---|---|
| ngscopeclient / scopehal (libscopehal) | https://github.com/ngscopeclient/scopehal | **BSD-3-Clause** (GitHub API) | C++ | Full Siglent driver incl. SDS2000X HD (E11 protocol); USBTMC (Linux `/dev/usbtmc`), VXI-11/LXI and raw socket transports | Most valuable reference for HD quirks. Active (last push 2026-11-23). Driver file https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp |
| Siglent programming guide | section 1.1 | Siglent copyright, not for redistribution | PDF | Authoritative command list | EN11G |
| pymeasure `SDS1000xHD` | https://github.com/pymeasure/pymeasure/blob/master/pymeasure/instruments/siglenttechnologies/siglent_sds1000xhd.py | MIT | Python | Tree-style channel/measure classes for SDS1000X HD | Good structure reference (SCPIMixin, Channel); targets SDS1000X HD, not 2000X HD |
| SCPI-Instrument-Control (formerly Siglent-Oscilloscope) | https://github.com/little-did-I-know/SCPI-Instrument-Control | MIT | Python | Multi-vendor; "hardware-tested" list: SDS800X HD, SDS1000X-E, SDS2000X Plus, SDS5000X | Active (2026-12-05). SDS2000X HD is not on its tested list (README). Has USB-TMC via pyvisa extra |
| sigrok `siglent-sds` driver | https://sigrok.org/gitweb/?p=libsigrok.git;a=tree;f=src/hardware/siglent-sds | **GPL-3.0-or-later** (libsigrok COPYING is GPLv3) | C | Legacy-dialect models only: SDS1000CML/CNL/DL/X/X+/X-E and SDS2000X (non-HD) per the model table in `api.c` | **Do not copy code.** Not usable for HD. A forum post says SDS2000X Plus/HD support is only a long-pending PR (UNVERIFIED). https://eevblog.com/forum/testgear/siglent-sds2000x-plus-hack/250 |
| MagnusJohansson/siglent-sds-mcp | https://github.com/MagnusJohansson/siglent-sds-mcp | MIT | TypeScript | MCP server, raw TCP 5025, 12 tools (channels, timebase, triggers, measure, waveform, screenshot), raw SCPI escape hatch behind env flag | README says tested on SDS1104X-E only, uses the old guide. Good MCP design reference (allow-listed hosts, audit log, query queue serialises commands, idle release because "the scope serves a single TCP client on port 5025"). Pushed 2026-12-04 |
| mp911de/siglent-scpi-mcp | https://github.com/mp911de/siglent-scpi-mcp | Apache-2.0 | TypeScript | MCP over Streamable HTTP, TCP 5025, Siglent scopes + SPD supplies; family routing table "SDS X HD -> EN11F SCPI" | README: one bench session on an SDS1204X HD; "found firmware behaviour the guides do not document" and "the SDS1204X HD engages its remote lock on its own during waveform transfers". Dangerous tools (reboot, shutdown, calibrate, LAN config, raw SCPI, screenshots, front panel lock) hidden by default. Strong safety-model reference. Created 2026-09 |
| wolog1/siglent-sds-mcp | https://github.com/wolog1/siglent-sds-mcp | **GPL-3.0** | Python | MCP (FastMCP) for **SDS824X HD**, raw TCP, auto-setup via measurements, UART decode, screenshots | Uses legacy-style commands (`WF? DAT2`, `WFSU`, `C?:TRLV`) on SDS800X HD firmware `4.8.12.1.1.6.5`. Documents `C?:TRLV` as problematic on that firmware. Not the same dialect or model. Read for ideas only; do not copy (GPL) |
| colingimenez/SCPI_MCP | https://github.com/colingimenez/SCPI_MCP | MIT | Python | General SCPI MCP (scope, AWG, DMM, PSU) | Small, new (2026-08); not reviewed in detail |
| lxkang00/oscilloscope-mcp | https://github.com/lxkang00/oscilloscope-mcp | none stated | Python | MCP for SDS2000X Plus over TCP | No licence file; do not copy. Not reviewed in detail |
| JoshGenao/SiglentSDS2000xPlusPy | https://github.com/JoshGenao/SiglentSDS2000xPlusPy | MIT | Python | Library for SDS2000X Plus | Not reviewed in detail |
| SukuWc/sds2000x-hd-tools | https://github.com/SukuWc/sds2000x-hd-tools | **GPL-3.0** | Python | Tools for SDS2000X HD | Empty README, last push 2023. Not reviewed |
| TopQuark12/SDS2000X-HD-Bode-Plus | https://github.com/TopQuark12/SDS2000X-HD-Bode-Plus | none stated | Python | "Experimental firmware for the Siglent SDS2000X HD, with improved bode plotting" | Modified firmware; **do not use or flash**. Mentioned only because it exists |
| tomverbeure/siglent_remote | https://github.com/tomverbeure/siglent_remote | not checked | notes | Author's notes on Siglent USBTMC/VXI-11 behaviour (SDS2304X, old firmware) | Source of the "reads larger than 2032 bytes hang the scope's USBTMC" report; Linux kernel driver context |
| PyPI `siglent-sds` | https://pypi.org/project/siglent-sds/ | not stated in metadata | Python | Interface to SDS series; mentions SDS2000X HD as possibly compatible, tested on SDS800X HD (per search result) | Python < 3.13 per metadata; low priority |

Other facts:

- A Microsoft blog describes an MCP server for a Rigol DHO814; irrelevant to Siglent: https://techcommunity.microsoft.com/blog/EducatorDeveloperBlog/connecting-github-copilot-to-my-oscilloscope/4555545.
- **No existing MCP server targets the SDS2000X HD or uses USBTMC.** Every Siglent MCP found uses raw TCP.

### 3.1 What is worth borrowing

- From scopehal: firmware-version parsing, the HD size/pagination workarounds, `PollTrigger` state machine, the "read to `#`, validate trailing 0A0A, flush on error" waveform reader, the `*OPT?` option probe, the handling of memory-depth/sample-rate changes (driver comments say the sample rate cannot be changed in Stop mode and memory depth has a similar run/stop restriction; the driver switches trigger state around these calls; exact HD behaviour UNVERIFIED), and the model-detection pattern. Licence permits reuse with attribution (BSD-3-Clause).
- From the MCP projects: tool surface design (typed tools, raw SCPI off by default, dangerous tools opt-in, front-panel lock opt-in with always-allowed unlock, single in-flight command queue, idle disconnect), audit logging, host allow-lists, screenshots as an opt-in tool.
- From mp911de: waveform scaling chain "confirmed end to end" on an HD model, and the remark that the HD locks the front panel during waveform transfers (to be re-tested on SDS2000X HD).

---

## 4. USBTMC on macOS

### 4.1 Options

| Option | Notes | Licence |
|---|---|---|
| **pyvisa + pyvisa-py (`@py`) + pyusb + libusb** | Pure Python. USB INSTR and USB RAW supported via PyUSB; pyvisa-py's docs say PyUSB needs a libusb backend. https://github.com/pyvisa/pyvisa-py (installation docs `docs/source/installation.rst`). Active (2026-11-24) | MIT (pyvisa, pyvisa-py), BSD-3-Clause (pyusb) |
| **Direct pyusb + own USBTMC layer** | Most control over timeouts, short packets, abort/clear recovery. Needs ~300 lines. Reference implementations: pyvisa-py's `protocols/usbtmc.py` | as above |
| python-usbtmc | https://github.com/python-ivi/python-usbtmc, last push 2024-02-15, effectively unmaintained | MIT |
| NI-VISA for macOS | Siglent's guide recommends NI-VISA. Availability and Apple Silicon support not verified here | Proprietary, UNVERIFIED |
| Linux `/dev/usbtmc` kernel driver | **Not applicable on macOS** | n/a |

Recommended: **pyvisa-py + pyusb + libusb** first (fastest to a working server; same pyvisa API later switches to `TCPIP0::<ip>::inst0::INSTR` for LAN/VXI-11 with the same `@py` backend, or to raw sockets), with the option to drop to direct pyusb if short-packet or timeout behaviour needs finer control.

### 4.2 macOS facts and gotchas

- No kernel USBTMC driver exists on macOS (the Linux kernel driver is `usbtmc`; macOS has no equivalent), so libusb can claim the device without detaching a kernel driver. This reasoning is **UNVERIFIED** against Apple documentation; confirm with a first `*IDN?` over libusb.
- libusb discovery: pyusb raises `NoBackendError` when libusb is not in a standard shared-library path; the PyUSB FAQ lists "libusb isn't in the standard shared library paths". https://github.com/pyusb/pyusb/blob/master/docs/faq.rst. Apple Silicon reports show Homebrew libusb in `/opt/homebrew/lib` not being found until `DYLD_LIBRARY_PATH=/opt/homebrew/lib` is set or the library is symlinked (https://www.github.com/eblot/pyftdi/issues/370 as cited in search results; a November 2025 Apple Community post reports the same problem on macOS 26.1 without a resolution). Alternatives: `libusb-package` (PyPI, Apache-2.0) which bundles libusb and is recommended in the PyUSB FAQ for Windows and says other platforms are supported (UNVERIFIED on macOS arm64).
- **USB hubs:** python-usbtmc reports "Overflow (error 84) or timeout (error 60) when using usb hub" on macOS and a direct connection fixing it, confirmed on an M1 MacBook Pro with a Siglent SPD1305X (a different instrument). https://github.com/python-ivi/python-usbtmc/issues/66. Plan to connect the scope directly to a Mac port.
- Device identity: Siglent vendor ID `0xF4EC`. Product IDs seen in public sources: `0xEE38` in the guide's example resource string (`USB0::0xF4EC::0xEE38::<serial>::INSTR`), `0x1010` for an SDS2352X-E (https://github.com/pyvisa/pyvisa-py/issues/436), `0x1410` for an SPD1305X. The product ID `0x100C` stated for the SDS2354X HD was **not found in any source**; treat it as UNVERIFIED and match on vendor ID plus the USBTMC interface class (0xFE/0x03) rather than a hard-coded PID.

### 4.3 Reported Siglent USBTMC pitfalls (other models; test on the HD)

- Siglent splits USBTMC Bulk-IN transfers into 64-byte packets in a way that confuses some host stacks; one user's patch to pyvisa-py's read loop (continue reading until the header's transfer length is satisfied) fixed it on Linux with Siglent SSA/SVA analysers. https://github.com/pyvisa/pyvisa-py/issues/468. A well-behaved implementation should loop on the bulk-in endpoint until `TransferSize` from the Bulk-IN header (bytes 4-7, little-endian) is satisfied, and also until the EOM bit is set.
- Empty zero-length bulk-in responses cause `struct.error: unpack_from requires a buffer of at least 4 bytes` in pyvisa-py's `BulkInMessage.from_bytes` on the SDS1104X-E; skipping empty reads let more data through, but a later timeout then required power-cycling the scope. https://github.com/pyvisa/pyvisa-py/issues/318. Same error with the SDS2352X-E, plus an intermittent truncated `*IDN?` reply (".1.20 R3") on a later run. https://github.com/pyvisa/pyvisa-py/issues/436. Open issues, so pyvisa-py's USB path is **not proven** for Siglent scopes.
- The Linux kernel USBTMC driver on one Siglent scope "hangs when it sees something it doesn't like, such as data packet requests larger than 2032 bytes (only a scope reboot helps)", and "2.8M: timeout after 5s ... after such a timeout -> USBTMC device hangs. Need to reboot scope" (notes for an SDS2304X on old firmware). https://github.com/ngscopeclient/scopehal/issues/214 (comment) and https://github.com/tomverbeure/siglent_remote/blob/master/README.md.
- SDS1104X-E firmware accepts a maximum USBTMC request size of 48 bytes in one analysis; scopehal added a configurable transfer-size workaround. https://github.com/ngscopeclient/scopehal/issues/652.
- Consequences for our design: use generous USB timeouts (guide example uses 30 s for waveform reads; the pyvisa default is 2 s), request reasonable bulk-in sizes, never abandon a transfer mid-way without issuing a USBTMC abort/clear sequence, and add a "reset interface" recovery path. Also keep `*IDN?`-style small queries separate from big blocks. All of this is **UNVERIFIED on the SDS2000X HD**; run an experiment ladder (`*IDN?` -> `:WAVeform:PREamble?` (346 B) -> 10 kpt DATA? -> 1 Mpt -> 10 Mpt).
- Large transfers over USB 2.0 (the scope's USB device port is USB 2.0: datasheet lists "USB 2.0 Device") are limited to ~480 Mbit/s, so a 10 Mpt 16-bit capture (20 MB) is on the order of a second at best; LAN (100 Mbit/s per datasheet, 10/100BaseT) is not faster. https://www.electrokit.com/upload/product/41019/41019447/SDS2000X%20HD_Datasheet_EN01A-6.pdf.

### 4.4 LAN notes (later phase)

- Raw socket 5025 and Telnet 5024 per the guide; VXI-11 (`TCPIP0::<ip>::inst0::INSTR`) shown in the guide's Python example. pyvisa-py VXI-11 discovery on macOS had a `TypeError` in `list_resources()` when a network interface had no netmask (closed): https://github.com/pyvisa/pyvisa-py/issues/474. Avoid `list_resources()`; open the resource directly.
- One report says port 5025 serves a single TCP client at a time on an SDS1104X-E ("A second client can open the socket but gets no replies"). https://github.com/MagnusJohansson/siglent-sds-mcp (README). Applicability to the HD and interplay of simultaneous USB and LAN sessions: **UNVERIFIED**.
- ngscopeclient notes a recurring "Socket read failed" warning on the SDS1104X-E (a TODO comment in the driver). https://github.com/ngscopeclient/scopehal/blob/master/scopehal/SiglentSCPIOscilloscope.cpp

---

## 5. Firmware quirks and versions

### 5.1 Versions

- Release record for SDS2000X HD: https://siglentna.com/download/31435 (PDF "SDS2000X HD Firmware Revision Record and Upgrade Instructions"). Latest entry in the copy I could read: **1.2.3.4, 12/16/2025** ("Fixed some issue on the production line. From user's perspective no difference with 1.2.3.1"). 1.2.3.1 is 11/4/2025. A newer release after December 2025 is **UNVERIFIED** (the page may lag the download site). The international firmware listing is https://int.siglent.com/download/firmwares/?ProId=63 (rendered with PHP warnings in search results, content not verified here).
- History: 1.1.8.0 first release; 1.2.0.0 (2022-04-26) adds Fixed Sample Rate / Fixed Memory Length acquire modes; 1.2.0.2 (2022-07-19) production fix; 1.2.1.1 (2022-09-05) "Force trigger strategy changed", math filter; 1.2.2.5 (2023-10-10) M1-M4, F1-F4, USB-GPIB adapter; 1.2.2.9 (2024-06-29) option 16LA made standard, "With low probability after start-up trace(s) not at Zero without input", SMB and IP-setting fixes; 1.2.2.20 (2025-08-13) touch screen no-response fix; 1.2.3.1 (2025-11-04) counter and delta-time SCPI commands, "SCPI commands don't work in some cases setting horizontal parameters" fixed, "Some SCPI issue on digital channels" fixed, WebServer inverted screenshot and virtual front panel, Run/Stop button.
- The release record's upgrade method: `.ads` file via USB stick (Utility > Menu > Maintenance > Upgrade) or via web server. The record lists "Version Compatibility" tested upgrade paths. **Nobody will update firmware** (per brief); the instrument's current version is **UNVERIFIED** until `*IDN?` is read.
- Rollback protection exists on newer hardware revisions for the SDS2000X Plus ("cannot downgrade to versions below 1.3.9R10 (due to rollback protection)"). https://github.com/ngscopeclient/scopehal/issues/784 (comment). Relevant only if firmware is ever touched.

### 5.2 Quirks relevant to remote control (HD where stated, otherwise other models)

| Quirk | Model/firmware | Source |
|---|---|---|
| `WAVeform:DATA?` header reported the number of **samples** rather than bytes in WORD mode | SDS2000X HD pre-1.2.3 (and SDS2000X Plus <= 1.3.9R6) | scopehal driver comments and https://github.com/ngscopeclient/scopehal/issues/784, /1016 |
| `WAVeform:MAXPoint?` page size not always honoured; actual first page can be smaller | SDS2000X HD 1.2.3.1 | driver comment ("driver 1.2.3.1 does not always honor the returned GetMaxPoints()") and issue 1016 |
| `:WAVEFORM:WIDTH` did not follow the 8/10-bit ADC mode switch | SDS2000X Plus 1.3.9R10-1.5.2R3 | https://github.com/ngscopeclient/scopehal/issues/784 |
| ADC mode cannot be changed while stopped; sample rate cannot be changed in Stop mode; memory depth also has a run/stop restriction | SDS2000X Plus (driver comments) | scopehal driver (`SetADCMode`, `SetSampleDepth`, `SetSampleRate`) |
| HD driver uses 16-bit samples by default and crashed/garbled when the driver's size assumptions were wrong | SDS3000X HD 10.0.4.2 | https://github.com/ngscopeclient/scopehal/issues/1016 (open) |
| Remote lock engaged by the scope itself during waveform transfers | SDS1204X HD | https://github.com/mp911de/siglent-scpi-mcp (README, "Front panel lock") |
| `C?:TRLV` (legacy trigger level) unreliable | SDS824X HD fw 4.8.12.1.1.6.5 (legacy dialect) | https://github.com/wolog1/siglent-sds-mcp (README) |
| Forced trigger needs ~1 s settle in the driver (`c_trigger_delay`) | SDS2000X Plus/HD driver | scopehal driver |
| Initial force trigger can leave the scope in continuous single-trigger operation | Siglent (issue open) | https://github.com/ngscopeclient/scopehal/issues/820 |
| Frequent `Socket read failed` warnings on SDS1104X-E over LAN | SDS1104X-E | scopehal driver header comment |
| `:SYST:BOARD?` froze an SDS2504X Plus on R12 firmware and required a hard power cycle (while `*IDN?` still worked) | SDS2000X Plus R12 | EEVblog thread cited by search results (https://eevblog.com/forum/testgear/siglent-sds2000x-plus-hack/250 - not independently confirmed). **Do not send undocumented queries.** |
| Documented trigger-level range `+-4.1 div` relative to vertical scale/offset for HD | SDS2000X HD | Guide EN11D (IIS threshold range table) and datasheet "Level: Internal +-4.1 div" |
| `Tektronix` emulation changes the SCPI dialect | all SDS2000X HD | user manual 32.5.5 |

Also from the EEVblog HD bug threads (not individually verified here): https://www.eevblog.com/forum/testgear/siglent-sds2000x-hd-missing-features-and-bugs/msg5916224/ . Those threads are about GUI/measurement behaviour more than SCPI; I did not find an SCPI-specific hang list for the HD there.

### 5.3 Mitigations to build into the server

- Serialise all I/O on one lock; one command in flight; always read the reply to a query before the next write.
- Use `*OPC?` after configuration commands that change acquisition (timebase, memory depth, resolution) and wait for `:TRIGger:STATus?` to be `Stop` before reading waveform data.
- After every mutating command, read the setting back and compare (no error queue is documented).
- Wrap each exchange with a bounded timeout and a recovery path (flush, USBTMC abort/clear, reconnect).
- Do not send queries that are not in the guide.
- Avoid changing vertical scale while a long acquisition is in progress (background ADC calibration, section 2.6).

---

## 6. Function-check support and published specifications

### 6.1 What can be checked remotely

- **Probe compensation / "Cal" output.** Front-panel terminal supplies "a 0-3 V, 1 kHz square wave" (user manual, "Probe Compensation / Ground Terminal") and the datasheet states "Calibration Signal: 1 kHz, 3 V Square". **No amplitude or frequency tolerance is published** (UNVERIFIED that none exists in the EN02B revision, which I could not fetch). Use it for: channel-to-channel consistency, edge/top-base shape, frequency (compared with the hardware counter and with the timebase spec), and probe attenuation settings. Do not use it as an absolute voltage reference. Sources: https://www.siglent.com/wp-content/uploads/2024/08/SDS2000X_HD_UserManual_EN01A.pdf, https://www.electrokit.com/upload/product/41019/41019447/SDS2000X%20HD_Datasheet_EN01A-6.pdf.
- **Built-in waveform generator.** Hardware is fitted ("a built-in function/arbitrary waveform generator module installed at the factory") but activation needs the paid option `SDS2000HD-FG` (user manual 6.3.5). Datasheet (optional): 1 channel, 25 MHz max, 125 MSa/s, 14-bit, +-1.5 V into 50 ohm (+-3 V into high-Z), sine/square/ramp/pulse/DC/noise/45 arbs, frequency accuracy +-50 ppm, 50 ohm output impedance +-2 %, DC offset accuracy +-(1 % of setting + 3 mV). Whether this instrument has the option is **UNVERIFIED** (query `*OPT?`, expect `FG` in the list per ngscopeclient). Control uses SDG-style `C1:...` syntax (section 1.4).
- **DVM** (3-digit, modes DC avg/DC RMS/AC RMS/PkPk/Amplitude) and **counter** (7 digits) give independent readouts of the same input; `:TRIGger:FREQuency?` works on older firmware.
- **Self-calibration** via `:SYSTem:SELFCal` (section 2.6) with the preconditions above.
- No documented SCPI self-test; the front-panel Screen/Keyboard/LED tests cannot be driven remotely.
- Screenshots via `:PRINt?`; `:SAVE:IMAGe` to local/USB.

### 6.2 Datasheet values a remote check could compare against

Source: SDS2000X HD datasheet **EN01A** (an electrokit-hosted copy), https://www.electrokit.com/upload/product/41019/41019447/SDS2000X%20HD_Datasheet_EN01A-6.pdf. The newer EN02B (https://int.siglent.com/u_file/download/26_04_02/SDS2000X%20HD_Datasheet_EN02B.pdf) returned HTTP 404/HTML when fetched, so **values may differ in EN02B (UNVERIFIED)**. All "typical" unless noted; test conditions are given in the datasheet footnotes.

| Item | SDS2354X HD (350 MHz) value | Notes |
|---|---|---|
| Bandwidth (-3 dB, 50 ohm) | 350 MHz | Upgradable to 500 MHz (option) |
| Rise time (typ, 50 ohm) | 1 ns | |
| Flatness (50 ohm) | 10 kHz-BW/10: +-0.5 dB; BW/10-BW/3: +-0.8 dB; BW/3-2BW/3: +1.0/-1.2 dB; 2BW/3-BW: +2.0/-2.5 dB | |
| Resolution / ENOB (typ) | 12 bit / 8.4 bit | ENOB test: 99.99 MHz input, -0.5 dBFS, 20 mV/div, 50 ohm |
| Noise floor (rms, 50 ohm, 1 mV/div) | **65 uV** | Measured with the "Stdev" measurement at 2 GSa/s, 10 Mpts/ch |
| Vertical scale | 1 Mohm: 0.5 mV/div-10 V/div; 50 ohm: 0.5 mV/div-1 V/div | 8 divisions |
| **DC gain accuracy (typ)** | 0.5 mV/div-4.95 mV/div: **+-1.5 %**; 5 mV/div-10 V/div: **+-0.5 %** | |
| **Offset accuracy** | **+-(0.5 % of offset setting + 0.5 % of full scale + 1 mV)** | |
| Offset range (1 Mohm) | 0.5-5 mV/div: +-1.6 V; 5.1-10 mV/div: +-4 V; 10.2-20 mV/div: +-8 V; 20.5-100 mV/div: +-16 V; 102-200 mV/div: +-80 V; 205 mV/div-1 V/div: +-160 V; 1.02-10 V/div: +-400 V | |
| Offset range (50 ohm) | 0.5-5 mV/div: +-1.6 V; 5.1-10: +-4 V; 10.2-20: +-8 V; 20.5 mV-1 V/div: +-10 V | |
| Input impedance | 1 Mohm: (1 Mohm +-2 %) \|\| (16 pF +-2 pF); 50 ohm: 50 ohm +-1 % | |
| AC coupling low-frequency response (-3 dB) | 5 Hz | |
| Bandwidth limits | 20 MHz, 200 MHz | |
| Time base | 1 ns/div-1000 s/div | Guide lists enum from 200 ps/div; datasheet lower limit 1 ns/div |
| **Timebase accuracy** | **+-2 ppm initial (0-50 C); +-0.5 ppm first-year aging; +-3 ppm 20-year aging** | |
| Channel skew | < 100 ps | |
| Ch-to-ch isolation (50 ohm) | > 60 dBc below 500 MHz; > 70 dBc below 350 MHz | |
| Max input | 1 Mohm: 400 Vpk (DC+AC); 50 ohm: 5 Vrms | **Safety limit for any test stimulus** |
| Trigger level | +-4.1 div internal; EXT +-0.61 V | |
| Sample rate / memory | 2 GSa/s interleaved, 1 GSa/s otherwise; up to 200/100 Mpts per channel | 20/10 Mpts in Average/ERES |
| Calibration output | 1 kHz, 3 V square | tolerance unpublished |
| Counter / DVM | 7-digit counter; DVM 3 digits, 20 ms gate | |

The datasheet also says (related to calibration validity): the specifications apply when "the oscilloscope calibration period is current" and after warm-up; the preceding text is on the datasheet's "Specifications" page (UNVERIFIED wording, line seen but not read in context).

Service manual (not retrievable here; HTTP 404): https://int.siglent.com/u_file/download/22_08_26/SDS2000X%20HD_ServiceManual_EN01A.pdf. Search results say it contains "4.1.4 Self-Calibration" and DC gain/offset/DC-measurement-accuracy verification procedures, which would be the authoritative basis for a function-check procedure; its contents are **UNVERIFIED**.

---

## 7. Suggested design implications (for the team)

- Dialect: tree-style E11 commands only; check `*IDN?` model string starts with `SDS2` and contains `HD`; parse firmware as 7 dotted fields.
- Treat these as risky and opt-in: `*RST`, `:RECall:FDEFault`, `:RECall:SERase`, `:SYSTem:SELFCal`, `:SYSTem:REBoot`, `:SYSTem:SHUTdown`, `:SYSTem:COMMunicate:LAN:*`, `:SYSTem:REMote ON` (front-panel lock), `:SAVE:*` writes to scope storage, WGEN output (energises the BNC output).
- Waveform tool: `STOP` -> source -> `WIDTH WORD` -> preamble -> pieces of the size actually returned; return both raw codes and scaled volts, expose the preamble fields, and verify code alignment against a DC level.
- Add a startup self-check that confirms Siglent emulation mode (tree-style response to a harmless query), options via `*OPT?`, and sets nothing else.
- Keep a hardware verification log so every "UNVERIFIED" item here is resolved empirically and recorded in the repo.

---

## 8. Unverified or unresolved items (checklist)

1. SDS2354X HD `*IDN?` string, firmware version, USB product ID (0x100C not found in any public source). Update after a later read-only hardware probe by the team (see probe-findings.md, not part of this research): USB `0xF4EC:0x100C` confirmed, firmware string has seven dotted fields (`2.5.0.1.2.3.4`, matching the format described in 1.3), `*OPT?` answered with a list of eleven `0` entries on that unit (so the `FG,...` names quoted from ngscopeclient did not appear), undefined headers return no reply plus `-113` in the error queue (so an error queue does exist), and `*ESR?`/`*STB?` worked. Items 4 and 9-10 below are therefore partly resolved there.
2. Whether a newer firmware than 1.2.3.4 or a newer guide than EN11G exists.
3. Datasheet EN02B contents (fetch failed; EN01A values used).
4. Whether `*OPT?`, `*CLS`, `*ESR?`, `*STB?`, `*TST?`, `:SYSTem:ERRor?` work on the HD; no documented error queue.
5. Sample alignment (left- vs right-aligned 12-bit in 16-bit words), byte order, support for `:WAVeform:BYTeorder` on HD, code_per_div in BYTE mode, `:WAVeform:MAXPoint?` value on HD, whether `PRINt?` returns a bare image or a `#N` block.
6. Sign convention of `delay` in the time formula (EN11G vs EN11D disagree).
7. `:SYSTem:SELFCal` behaviour over USB (duration, whether USB drops, whether a user acknowledgement is required, status query semantics), and whether it is safe unattended.
8. macOS USB path: libusb discovery on Apple Silicon, behaviour of pyvisa-py/pyusb with this scope, hub sensitivity, large-transfer limits, need for abort/clear recovery; pyvisa-py has open Siglent USB bugs (#318, #436) on other models.
9. Single-client limit on socket 5025 and USB+LAN concurrency on the HD; automatic remote-lock during waveform transfers on the HD.
10. Whether `SDS2000HD-FG` option is installed on this unit; WGEN SDG-style syntax on the HD.
11. Calibration-output amplitude/frequency tolerances (not published in the documents read).
12. Whether HD accepts legacy-dialect commands as aliases; whether a SCPI query for the Emulation setting exists.
13. Service-manual verification procedure contents (not fetched).
14. Licence of `siglent-sds` (PyPI) and `tomverbeure/siglent_remote`; contents of `colingimenez/SCPI_MCP`, `lxkang00/oscilloscope-mcp`, `JoshGenao/SiglentSDS2000xPlusPy`, `SukuWc/sds2000x-hd-tools` were not reviewed.
15. Siglent NI-VISA on macOS as a transport option (not checked).

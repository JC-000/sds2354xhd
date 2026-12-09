# Setter status (generated)

Generated from `src/siglent_sds2354xhd/status.py` (`python -m siglent_sds2354xhd.status > docs/surface-status.md`);
a test keeps it in step. **verified**: sent live on this unit, read back, health check passed. **verified_same_value**: verified only by
writing back the value the setting already had; other values are accepted, but the result's read-back / `applied` flag is the safety net and the
first use of a new value carries a caution. `(index 1 only)`: decode bus 1 / math F1 only. **unverified**:
implemented from the programming guide, refused by every tool and raw path until verified. **known-hang**:
hung the instrument, or is the same setter as one that did (see the note); never sent.

| Group | Setting | Status | Note |
|---|---|---|---|
| trigger.edge | coupling | unverified |  |
| trigger.edge | hldevent | unverified |  |
| trigger.edge | hldtime | unverified |  |
| trigger.edge | holdoff | unverified | NOT verified: TIME and OFF were each sent live (observed twice each, 2026-12-09) through sds_set_trigger (TIME by setting a hold-off time, OFF by holdoff=0); EVENts was never sent on the edge trigger. sds_trigger_config refuses this setter |
| trigger.edge | hstart | unverified |  |
| trigger.edge | impedance | unverified |  |
| trigger.edge | level | unverified |  |
| trigger.edge | nreject | unverified |  |
| trigger.edge | slope | unverified |  |
| trigger.edge | source | unverified |  |
| trigger.slope | coupling | unverified |  |
| trigger.slope | hldevent | unverified |  |
| trigger.slope | hldtime | unverified |  |
| trigger.slope | hlevel | verified |  |
| trigger.slope | holdoff | unverified |  |
| trigger.slope | hstart | unverified |  |
| trigger.slope | limit | verified |  |
| trigger.slope | llevel | verified |  |
| trigger.slope | nreject | unverified |  |
| trigger.slope | slope | verified |  |
| trigger.slope | source | verified | verified: C2 then C1 set and read back (one unit, 2026-12-09 13:38:33); C3 and C4 by extension (never sent; the tool requires the channel to be on) |
| trigger.slope | tlower | verified | accepted; clipped or ignored depending on limit mode and tupper |
| trigger.slope | tupper | verified |  |
| trigger.pulse | coupling | verified |  |
| trigger.pulse | hldevent | unverified |  |
| trigger.pulse | hldtime | unverified |  |
| trigger.pulse | holdoff | unverified |  |
| trigger.pulse | hstart | unverified |  |
| trigger.pulse | level | verified |  |
| trigger.pulse | limit | verified |  |
| trigger.pulse | nreject | verified |  |
| trigger.pulse | polarity | verified |  |
| trigger.pulse | source | verified | verified: C1 then C2 set and read back (one unit, 2026-12-09 13:38:32); C3 and C4 by extension (never sent; the tool requires the channel to be on) |
| trigger.pulse | tlower | verified | verified numerically (one unit): 1.8e-4 under limit INNer (read back 0.00018, tupper 0.00024, 2026-12-09 13:38:32) and 1.5E-04 under limit GREATerthan (read back 1.50E-04, 13:57:05). Under OUTer: not applied at 13:57:04 (1.0E-04 accepted without error, read back 2.00E-09, the upper limit had not been set first), applied at 15:22:06 with tupper set first (2E-4, then tlower 1E-4, read back 1.00E-04); in one call the driver sends tupper first and reads tlower back, and says so if it was not applied. Under LESSthan never sent: refused (trigger.pulse.tlower.other_limit). sds_trigger_config reads the limit mode itself just before. Numeric values other than the ones above are by extension |
| trigger.pulse | tupper | verified | accepted; the scope ignores it unless the limit mode uses it (read-back shows 2e-09) |
| trigger.video | fcnt | unverified | accepted but read back unchanged (ignored in the found state, e.g. a custom-only setting): not verified |
| trigger.video | field | verified |  |
| trigger.video | frate | verified |  |
| trigger.video | interlace | verified |  |
| trigger.video | lcnt | verified_same_value | verified with a same-value write only |
| trigger.video | level | verified_same_value | verified with a same-value write only |
| trigger.video | line | verified_same_value | verified with a same-value write only |
| trigger.video | source | verified_same_value | verified with a same-value write only |
| trigger.video | standard | verified |  |
| trigger.video | sync | verified |  |
| trigger.window | clevel | unverified |  |
| trigger.window | coupling | verified |  |
| trigger.window | dlevel | unverified |  |
| trigger.window | hldevent | verified_same_value | verified with a same-value write only |
| trigger.window | hldtime | verified_same_value | verified with a same-value write only |
| trigger.window | hlevel | verified_same_value | verified with a same-value write only |
| trigger.window | holdoff | verified |  |
| trigger.window | hstart | verified |  |
| trigger.window | llevel | verified_same_value | verified with a same-value write only |
| trigger.window | nreject | verified |  |
| trigger.window | source | verified_same_value | verified with a same-value write only |
| trigger.window | type | verified |  |
| trigger.interval | coupling | verified |  |
| trigger.interval | hldevent | verified_same_value | verified with a same-value write only |
| trigger.interval | hldtime | verified_same_value | verified with a same-value write only |
| trigger.interval | holdoff | verified |  |
| trigger.interval | hstart | verified |  |
| trigger.interval | level | verified_same_value | verified with a same-value write only |
| trigger.interval | limit | verified |  |
| trigger.interval | nreject | verified |  |
| trigger.interval | slope | verified |  |
| trigger.interval | source | verified_same_value | verified with a same-value write only |
| trigger.interval | tlower | verified_same_value | verified with a same-value write only |
| trigger.interval | tupper | verified_same_value | verified with a same-value write only |
| trigger.dropout | coupling | verified |  |
| trigger.dropout | hldevent | verified_same_value | verified with a same-value write only |
| trigger.dropout | hldtime | verified_same_value | verified with a same-value write only |
| trigger.dropout | holdoff | verified |  |
| trigger.dropout | hstart | verified |  |
| trigger.dropout | level | verified_same_value | verified with a same-value write only |
| trigger.dropout | nreject | verified |  |
| trigger.dropout | slope | verified |  |
| trigger.dropout | source | verified_same_value | verified with a same-value write only |
| trigger.dropout | time | verified_same_value | verified with a same-value write only |
| trigger.dropout | type | verified |  |
| trigger.runt | coupling | verified |  |
| trigger.runt | hldevent | verified_same_value | verified with a same-value write only |
| trigger.runt | hldtime | verified_same_value | verified with a same-value write only |
| trigger.runt | hlevel | verified_same_value | verified with a same-value write only |
| trigger.runt | holdoff | verified |  |
| trigger.runt | hstart | verified |  |
| trigger.runt | limit | verified |  |
| trigger.runt | llevel | verified_same_value | verified with a same-value write only |
| trigger.runt | nreject | verified |  |
| trigger.runt | polarity | verified |  |
| trigger.runt | source | verified_same_value | verified with a same-value write only |
| trigger.runt | tlower | verified_same_value | verified with a same-value write only |
| trigger.runt | tupper | verified_same_value | verified with a same-value write only |
| trigger.pattern | hldevent | unverified |  |
| trigger.pattern | hldtime | unverified |  |
| trigger.pattern | holdoff | unverified |  |
| trigger.pattern | hstart | unverified |  |
| trigger.pattern | input | known-hang |  |
| trigger.pattern | level | unverified |  |
| trigger.pattern | limit | unverified |  |
| trigger.pattern | logic | unverified |  |
| trigger.pattern | tlower | unverified |  |
| trigger.pattern | tupper | unverified |  |
| trigger.qualified | elevel | verified_same_value | verified with a same-value write only |
| trigger.qualified | eslope | verified |  |
| trigger.qualified | esource | verified_same_value | verified with a same-value write only |
| trigger.qualified | limit | verified |  |
| trigger.qualified | qlevel | verified_same_value | verified with a same-value write only |
| trigger.qualified | qsource | verified_same_value | verified with a same-value write only |
| trigger.qualified | tlower | verified_same_value | verified with a same-value write only |
| trigger.qualified | tupper | verified_same_value | verified with a same-value write only |
| trigger.qualified | type | verified_same_value | verified with a same-value write only |
| trigger.nedge | source | verified_same_value | verified with a same-value write only |
| trigger.nedge | slope | verified |  |
| trigger.nedge | idle | verified_same_value | verified with a same-value write only |
| trigger.nedge | edge | verified_same_value | verified with a same-value write only |
| trigger.nedge | level | verified_same_value | verified with a same-value write only |
| trigger.nedge | holdoff | verified |  |
| trigger.nedge | hldtime | verified_same_value | verified with a same-value write only |
| trigger.nedge | hldevent | verified_same_value | verified with a same-value write only |
| trigger.nedge | hstart | unverified |  |
| trigger.nedge | nreject | verified |  |
| trigger.delay | source | known-hang |  |
| trigger.delay | source2 | unverified |  |
| trigger.delay | slope | unverified |  |
| trigger.delay | slope2 | unverified |  |
| trigger.delay | level | unverified |  |
| trigger.delay | level2 | unverified |  |
| trigger.delay | limit | unverified |  |
| trigger.delay | tupper | unverified |  |
| trigger.delay | tlower | unverified |  |
| trigger.shold | type | verified |  |
| trigger.shold | csource | verified_same_value | verified with a same-value write only |
| trigger.shold | cthreshold | verified_same_value | verified with a same-value write only |
| trigger.shold | slope | verified |  |
| trigger.shold | dsource | unverified |  |
| trigger.shold | dthreshold | verified_same_value | verified with a same-value write only |
| trigger.shold | level | verified |  |
| trigger.shold | limit | verified |  |
| trigger.shold | tupper | verified_same_value | verified with a same-value write only |
| trigger.shold | tlower | verified_same_value | verified with a same-value write only |
| trigger.iic | address | verified_same_value | verified with a same-value write only |
| trigger.iic | alength | unverified |  |
| trigger.iic | condition | verified |  |
| trigger.iic | dat2 | verified_same_value | verified with a same-value write only |
| trigger.iic | data | verified_same_value | verified with a same-value write only |
| trigger.iic | dlength | verified_same_value | verified with a same-value write only |
| trigger.iic | limit | verified |  |
| trigger.iic | rwbit | verified |  |
| trigger.iic | sclsource | verified_same_value | verified with a same-value write only |
| trigger.iic | sclthreshold | verified_same_value | verified with a same-value write only |
| trigger.iic | sdasource | unverified |  |
| trigger.iic | sdathreshold | verified_same_value | verified with a same-value write only |
| trigger.spi | bitorder | verified |  |
| trigger.spi | clksource | verified_same_value | verified with a same-value write only |
| trigger.spi | clkthreshold | verified_same_value | verified with a same-value write only |
| trigger.spi | cssource | unverified |  |
| trigger.spi | csthreshold | verified_same_value | verified with a same-value write only |
| trigger.spi | cstype | verified_same_value | verified with a same-value write only |
| trigger.spi | data | unverified |  |
| trigger.spi | dlength | verified_same_value | verified with a same-value write only |
| trigger.spi | latchedge | verified |  |
| trigger.spi | misosource | unverified |  |
| trigger.spi | misothreshold | verified_same_value | verified with a same-value write only |
| trigger.spi | mosisource | unverified |  |
| trigger.spi | mosithreshold | verified_same_value | verified with a same-value write only |
| trigger.spi | ncssource | unverified |  |
| trigger.spi | ncsthreshold | verified_same_value | verified with a same-value write only |
| trigger.spi | ttype | verified |  |
| trigger.uart | baud | verified_same_value | verified with a same-value write only |
| trigger.uart | bitorder | verified |  |
| trigger.uart | condition | verified |  |
| trigger.uart | data | verified_same_value | verified with a same-value write only |
| trigger.uart | dlength | verified_same_value | verified with a same-value write only |
| trigger.uart | idle | verified |  |
| trigger.uart | limit | verified |  |
| trigger.uart | parity | verified |  |
| trigger.uart | rxsource | verified_same_value | verified with a same-value write only |
| trigger.uart | rxthreshold | verified_same_value | verified with a same-value write only |
| trigger.uart | stop | verified_same_value | verified with a same-value write only |
| trigger.uart | ttype | verified | verified, both values RX and TX set and read back (one unit, 2026-12-09 13:38:33) |
| trigger.uart | txsource | unverified |  |
| trigger.uart | txthreshold | verified_same_value | verified with a same-value write only |
| trigger.lin | baud | verified_same_value | verified with a same-value write only |
| trigger.lin | condition | verified |  |
| trigger.lin | dat2 | verified_same_value | verified with a same-value write only |
| trigger.lin | data | verified_same_value | verified with a same-value write only |
| trigger.lin | error_checksum | verified |  |
| trigger.lin | error_dlength | verified_same_value | verified with a same-value write only |
| trigger.lin | error_id | verified_same_value | verified with a same-value write only |
| trigger.lin | error_parity | verified |  |
| trigger.lin | error_sync | verified |  |
| trigger.lin | id | verified_same_value | verified with a same-value write only |
| trigger.lin | source | verified_same_value | verified with a same-value write only |
| trigger.lin | standard | verified |  |
| trigger.lin | threshold | verified_same_value | verified with a same-value write only |
| trigger.can | baud | verified_same_value | verified with a same-value write only |
| trigger.can | condition | verified |  |
| trigger.can | dat2 | verified_same_value | verified with a same-value write only |
| trigger.can | data | verified_same_value | verified with a same-value write only |
| trigger.can | id | verified_same_value | verified with a same-value write only |
| trigger.can | idlength | unverified |  |
| trigger.can | source | verified_same_value | verified with a same-value write only |
| trigger.can | threshold | verified_same_value | verified with a same-value write only |
| trigger.flexray | baud | unverified |  |
| trigger.flexray | condition | unverified |  |
| trigger.flexray | frame_compare | unverified |  |
| trigger.flexray | frame_cycle | unverified |  |
| trigger.flexray | frame_id | unverified |  |
| trigger.flexray | frame_repetition | unverified |  |
| trigger.flexray | source | unverified |  |
| trigger.flexray | threshold | unverified |  |
| trigger.canfd | bauddata | unverified |  |
| trigger.canfd | baudnominal | unverified |  |
| trigger.canfd | condition | unverified |  |
| trigger.canfd | dat2 | unverified |  |
| trigger.canfd | data | unverified |  |
| trigger.canfd | ftype | unverified |  |
| trigger.canfd | id | unverified |  |
| trigger.canfd | idlength | unverified |  |
| trigger.canfd | source | unverified |  |
| trigger.canfd | threshold | unverified |  |
| trigger.iis | avariant | unverified |  |
| trigger.iis | bclksource | unverified |  |
| trigger.iis | bclkthreshold | unverified |  |
| trigger.iis | bitorder | unverified |  |
| trigger.iis | channel | unverified |  |
| trigger.iis | compare | unverified |  |
| trigger.iis | condition | unverified |  |
| trigger.iis | dlength | unverified |  |
| trigger.iis | dsource | unverified |  |
| trigger.iis | dthreshold | unverified |  |
| trigger.iis | latchedge | unverified |  |
| trigger.iis | lch | unverified |  |
| trigger.iis | value | unverified |  |
| trigger.iis | wssource | unverified |  |
| trigger.iis | wsthreshold | unverified |  |
| trigger.sent | source | unverified |  |
| trigger.sent | threshold | unverified |  |
| decode.iic | rwbit | unverified |  |
| decode.iic | sclsource | unverified |  |
| decode.iic | sclthreshold | unverified |  |
| decode.iic | sdasource | unverified |  |
| decode.iic | sdathreshold | unverified |  |
| decode.spi | bitorder | unverified |  |
| decode.spi | clksource | unverified |  |
| decode.spi | clkthreshold | unverified |  |
| decode.spi | cssource | unverified |  |
| decode.spi | csthreshold | unverified |  |
| decode.spi | cstype | unverified |  |
| decode.spi | dlength | unverified |  |
| decode.spi | latchedge | unverified |  |
| decode.spi | misosource | unverified |  |
| decode.spi | misothreshold | unverified |  |
| decode.spi | mosisource | unverified |  |
| decode.spi | mosithreshold | unverified |  |
| decode.spi | ncssource | unverified |  |
| decode.spi | ncsthreshold | unverified |  |
| decode.uart | baud | verified_same_value (index 1 only) | verified with a same-value write only |
| decode.uart | bitorder | verified (index 1 only) |  |
| decode.uart | dlength | verified_same_value (index 1 only) | verified with a same-value write only |
| decode.uart | idle | verified (index 1 only) |  |
| decode.uart | parity | verified (index 1 only) |  |
| decode.uart | rxsource | verified_same_value (index 1 only) | verified with a same-value write only |
| decode.uart | rxthreshold | verified (index 1 only) | verified on bus 1 UART with 1.65 V (one unit, 2026-12-09 13:05, decode and bus ON, both sources C1): setting the rx threshold ALSO changed the tx threshold (both read 1.65). Bus 2 is unverified |
| decode.uart | stop | verified_same_value (index 1 only) | verified with a same-value write only |
| decode.uart | txsource | verified_same_value (index 1 only) | verified with a same-value write only |
| decode.uart | txthreshold | verified (index 1 only) | verified on bus 1 UART with 1.65 V (one unit, 2026-12-09 13:05, decode and bus ON, both sources C1): the read-back showed rx and tx both 1.65. Bus 2 is unverified |
| decode.can | baud | unverified |  |
| decode.can | source | unverified |  |
| decode.can | threshold | unverified |  |
| decode.lin | baud | unverified |  |
| decode.lin | source | unverified |  |
| decode.lin | threshold | unverified |  |
| decode.flexray | baud | unverified |  |
| decode.flexray | source | unverified |  |
| decode.flexray | threshold | unverified |  |
| decode.canfd | bauddata | unverified |  |
| decode.canfd | baudnominal | unverified |  |
| decode.canfd | source | unverified |  |
| decode.canfd | threshold | unverified |  |
| decode.iis | annotate | unverified |  |
| decode.iis | avariant | unverified |  |
| decode.iis | bclksource | unverified |  |
| decode.iis | bclkthreshold | unverified |  |
| decode.iis | bitorder | unverified |  |
| decode.iis | dlength | unverified |  |
| decode.iis | dsource | unverified |  |
| decode.iis | dthreshold | unverified |  |
| decode.iis | latchedge | unverified |  |
| decode.iis | lch | unverified |  |
| decode.iis | sbit | unverified |  |
| decode.iis | wssource | unverified |  |
| decode.iis | wsthreshold | unverified |  |
| decode.m1553 | lthreshold | unverified |  |
| decode.m1553 | source | unverified |  |
| decode.m1553 | uthreshold | unverified |  |
| decode.sent | source | unverified |  |
| decode.sent | threshold | unverified |  |
| decode.sent | format | unverified |  |
| decode.sent | clock | unverified |  |
| decode.sent | tolerance | unverified |  |
| decode.sent | idle | unverified |  |
| decode.sent | length | unverified |  |
| decode.sent | crc | unverified |  |
| decode.sent | ppulse | unverified |  |
| decode.manchester | source | unverified |  |
| decode.manchester | threshold | unverified |  |
| decode.manchester | baud | unverified |  |
| decode.manchester | polarity | unverified |  |
| decode.manchester | idle | unverified |  |
| decode.manchester | ibits | unverified |  |
| decode.manchester | start | unverified |  |
| decode.manchester | ssize | unverified |  |
| decode.manchester | hsize | unverified |  |
| decode.manchester | tsize | unverified |  |
| decode.manchester | wsize | unverified |  |
| decode.manchester | dsize | unverified |  |
| decode.manchester | display | unverified |  |
| decode.manchester | bitorder | unverified |  |
| decode.bus | format | verified (index 1 only) |  |
| decode.bus | protocol | verified (index 1 only) |  |
| search.edge | source | verified_same_value | verified with a same-value write only (C1); written with search off |
| search.edge | slope | verified |  |
| search.edge | level | verified_same_value | verified with a same-value write only (0 V); written with search off |
| search.slope | source | verified_same_value | verified with a same-value write only |
| search.slope | slope | unverified |  |
| search.slope | hlevel | verified_same_value | verified with a same-value write only |
| search.slope | llevel | verified_same_value | verified with a same-value write only |
| search.slope | limit | verified |  |
| search.slope | tupper | verified_same_value | verified with a same-value write only |
| search.slope | tlower | verified_same_value | verified with a same-value write only |
| search.pulse | source | verified_same_value | verified with a same-value write only |
| search.pulse | polarity | unverified | accepted but read back unchanged EVEN with the feature on: not verified |
| search.pulse | level | verified_same_value | verified with a same-value write only |
| search.pulse | limit | verified |  |
| search.pulse | tupper | verified_same_value | verified with a same-value write only |
| search.pulse | tlower | verified_same_value | verified with a same-value write only |
| search.interval | source | verified_same_value | verified with a same-value write only |
| search.interval | slope | unverified |  |
| search.interval | level | verified_same_value | verified with a same-value write only |
| search.interval | limit | verified |  |
| search.interval | tupper | verified_same_value | verified with a same-value write only |
| search.interval | tlower | verified_same_value | verified with a same-value write only |
| search.runt | source | verified_same_value | verified with a same-value write only |
| search.runt | polarity | unverified | accepted but read back unchanged EVEN with the feature on: not verified |
| search.runt | hlevel | verified_same_value | verified with a same-value write only |
| search.runt | llevel | verified_same_value | verified with a same-value write only |
| search.runt | limit | verified |  |
| search.runt | tupper | verified_same_value | verified with a same-value write only |
| search.runt | tlower | verified_same_value | verified with a same-value write only |
| function | average_num | unverified |  |
| function | diff_dx | unverified |  |
| function | eres_bits | unverified |  |
| function | fft_autoset | unverified |  |
| function | fft_hcenter | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_span | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_load | unverified |  |
| function | fft_mode | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_points | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_reset | unverified |  |
| function | fft_rlevel | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_scale | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_search | verified (index 1 only) |  |
| function | fft_search_excursion | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_search_mon | unverified |  |
| function | fft_search_porder | verified (index 1 only) |  |
| function | fft_search_table | verified (index 1 only) |  |
| function | fft_search_table_delta | verified (index 1 only) |  |
| function | fft_search_table_frequency | verified (index 1 only) |  |
| function | fft_search_threshold | verified_same_value (index 1 only) | verified with a same-value write only |
| function | fft_unit | unverified |  |
| function | fft_window | verified (index 1 only) |  |
| function | filter_type | verified (index 1 only) |  |
| function | integrate_gate | unverified |  |
| function | integrate_offset | unverified |  |
| function | interpolate_coef | unverified |  |
| function | invert | unverified |  |
| function | label | unverified |  |
| function | label_text | unverified |  |
| function | maxhold_sweeps | unverified |  |
| function | minhold_sweeps | unverified |  |
| function | operation | verified (index 1 only) | verified for ADD, FFT and FILTer only (the only values ever set on this unit), only while the function is ON: ignored while it is off. FILTer: stage 4b, 2026-12-07 16:00:05 (set, read back, F1 ON). FFT and ADD with F1 ON: 2026-12-09 13:29:48 (ADD, with FFT shown on the unit's screen) and 13:57:06-13:57:07 (FFT then ADD, each read back). The tool refuses every other value (math.operation.other_values), and reads the generic fields (invert, position, scale, source2, label, label text, source1) under ADD; under FFT with the function on it reads only the operation, source1, label, label text and the fft_* fields |
| function | position | unverified |  |
| function | scale | unverified |  |
| function | source1 | verified (index 1 only) | verified on function 1 only (the index rule), function ON, operation ADD (C2 then C1 set and read back, one unit, 2026-12-09 13:38:33) and operation FFT (C2 read back, then C1, 13:57:06-13:57:07); channels C3 and C4 by extension (never sent). The tool reads the operation IN FORCE just before and refuses the setter unless it is ADD or FFT (math.source1.other_operation), and while the function is off |
| function | source2 | unverified |  |
| measure | astrategy | verified |  |
| measure | astrategy_base | unverified |  |
| measure | astrategy_top | unverified |  |
| measure | gate | verified | accepted without error but read back OFF after ON (ignored in the default state): not verified |
| measure | gate_ga | verified_same_value | verified with a same-value write only |
| measure | gate_gb | verified_same_value | verified with a same-value write only |
| measure | mode | unverified |  |
| measure | rdisplay | verified |  |
| measure | threshold_source | verified_same_value | verified with a same-value write only (C1) |
| measure | threshold_type | verified |  |
| measure | threshold_absolute | unverified |  |
| measure | threshold_percent | unverified |  |
| measure.adv | statistics | verified | verified ON and OFF (one unit, 2026-12-09 12:53), measurement ON and mode ADVanced only: sds_measure_advanced sends it through the `statistics` argument and refuses it in any other state |
| measure.adv | style | unverified | NOT verified: :MEASure:ADVanced:STYLe was never sent |
| display | axis | verified |  |
| display | axis_mode | verified |  |
| display | axis_position | verified |  |
| display | backlight | unverified |  |
| display | clear | unverified |  |
| display | color | verified |  |
| display | graticule | verified_same_value | verified with a same-value write only (40) |
| display | gridstyle | verified |  |
| display | hidemenu | unverified |  |
| display | intensity | verified_same_value | verified with a same-value write only (50) |
| display | menu | verified |  |
| display | menu_hide | verified |  |
| display | persistence | verified_same_value | verified with a same-value write only (OFF) |
| display | transparence | verified_same_value | verified with a same-value write only (80) |
| display | type | verified |  |
| mtest | function_buzzer | verified | accepted without error but read back OFF after ON (ignored while mask test is off): not verified |
| mtest | function_cof | unverified | rejected with -200,Execution error even with the feature on: not verified |
| mtest | function_fth | unverified | accepted but read back unchanged EVEN with the feature on: not verified |
| mtest | function_sof | verified |  |
| mtest | idisplay | verified | accepted, read back unchanged (ignored while mask test is off): not verified |
| mtest | operate | verified | verified ON and OFF (one unit, 2026-12-09 12:55:31) with the mask test already ON and a mask made at the panel; sds_mask_test refuses it unless the mask test reads ON before the call and is not switched in the same call |
| mtest | reset | unverified |  |
| mtest | source | verified_same_value | verified with a same-value write only (C1) |
| mtest | type | verified |  |
| counter | level | verified_same_value | verified with a same-value write only (0 V) |
| counter | mode | verified |  |
| counter | source | verified_same_value | verified with a same-value write only (C1) |
| counter | statistics | verified |  |
| counter | statistics_reset | unverified |  |
| counter | totalizer_gate | unverified |  |
| counter | totalizer_gate_level | unverified |  |
| counter | totalizer_gate_slope | unverified |  |
| counter | totalizer_gate_type | unverified |  |
| counter | totalizer_reset | unverified |  |
| counter | totalizer_slope | unverified |  |
| dvm | alarm | verified | accepted, read back unchanged (ignored while the DVM is off): not verified |
| dvm | arange | verified | accepted, read back unchanged (ignored while the DVM is off): not verified |
| dvm | hold | verified | accepted, read back unchanged (ignored while the DVM is off): not verified |
| dvm | mode | verified |  |
| dvm | source | verified_same_value | verified with a same-value write only (C1) |
| digital | active | unverified |  |
| digital | height | unverified |  |
| digital | position | unverified |  |
| digital | skew | unverified |  |
| system | buzzer | verified |  |
| system | ssaver | verified |  |
| history | interval | verified_same_value | verified with a same-value write only (1e-06) |
| history | play | unverified |  |
| acquire | amode | verified |  |
| acquire | interpolation | unverified |  |
| acquire | mmanagement | verified |  |
| acquire | mode | unverified |  |
| acquire | mdepth | unverified |  |
| acquire | resolution | unverified |  |
| acquire | sequence | unverified |  |
| acquire | sequence_count | unverified |  |
| acquire | srate | unverified |  |
| acquire | type | unverified |  |
| search | mode | verified | NOT verified: `:SEARch:MODE SLOPe` was accepted but read back EDGE while search was off (ignored) |
| search | copy | unverified |  |

| Command | Status | Note |
|---|---|---|
| trigger.type | verified | all 22 types accepted and read back |
| decode.enable | verified | :DECode ON|OFF and :DECode:BUS1 ON|OFF (BUS 1 ONLY): accepted, read back; NOTE it rewrote the decode thresholds (see decode.uart) |
| decode.protocol.other_values | unverified | :DECode:BUS<n>:PROTocol with a protocol other than UART or IIC: never sent |
| decode.enable.other_bus | unverified | :DECode:BUS2 ON|OFF: never sent |
| decode.list_view | verified | :DECode:LIST D1 then OFF (one unit, 2026-12-09 13:38:34, decode ON and bus 1 ON; through the driver's own decode_config with allow_unverified, so the command spelling is the driver's, not a quoted wire line): each read back, error queue empty, unit alive. D2 was never set |
| decode.list_view.d2 | unverified | :DECode:LIST D2: never set |
| decode.list_view.other_state | unverified | :DECode:LIST with decode off, bus 1 off or for another bus: never set (observed with decode and bus 1 ON) |
| math.source1.other_operation | unverified | :FUNCtion<x>:SOURce1 with an operation IN FORCE (read by the driver just before) other than ADD or FFT: never set (observed on F1 with the function ON, under ADD 2026-12-09 13:38:33 and under FFT 13:57:06-13:57:07) |
| math.operation.other_values | unverified | :FUNCtion<x>:OPERation with a value other than ADD, FFT or FILTer: never set (the other 19 values of the guide were never sent to this unit) |
| math.enable | verified | :FUNCtion1 ON|OFF (F1 ONLY): accepted, read back |
| math.enable.other_function | unverified | :FUNCtion2-4 ON|OFF: never sent |
| mask_test.enable | verified | :MTESt ON|OFF: accepted, read back |
| history.enable | verified | :HISTory ON (once) and :HISTory OFF (twice) (one unit, 2026-12-09 12:50), each read back, error queue empty, unit alive. ON stops the acquisition (status Stop, the newest frames are shown); OFF resumes it (status Trig'd) |
| digital.enable | unverified | :DIGital ON|OFF |
| search.enable | verified | :SEARch ON|OFF: accepted, read back |
| advanced.config | verified | NARROW (one unit, 2026-12-09, measurement ON, mode ADVanced): with statistics ON, 12:53 item P3 TYPE FREQ, SOURce1 C2, ON and OFF (the item's value and statistics answered); 13:37:32-13:37:41 P3 TYPE set and read back for PKPK, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID and DUTY, P3 SOURce1 C1 (read back) and C2, P3 ON and OFF, and P4 TYPE FREQ, SOURce1 C2, ON and OFF (P4 OFF read back; the other items were followed by a value answering, not by a read-back of the setting); with statistics OFF (13:57:01-13:57:03) P3 TYPE PKPK, SOURce1 C2 and ON each read back, :P3:VAL? answered a number, then P3 OFF; unit alive and error queue empty throughout. By extension, never sent: items 1, 2 and 5-12 as setters (the item number is numeric, the driver allows 1-12), source1 C3 and C4 (any of C1-C4 that is on), types only the fifteen above (see the advanced.config.* rows) |
| advanced.config.other_types | unverified | an item type other than the fifteen set on 2026-12-09 13:37 (for example OVSP, which was only read, or ALL): never set |
| advanced.config.source2 | unverified | :MEASure:ADVanced:P<n>:SOURce2: never sent |
| advanced.other_state | unverified | an advanced-measurement or statistics setter with measurement off or the mode not ADVanced: never sent |
| advanced.statistics | verified | :MEASure:ADVanced:STATistics ON, OFF and :STATistics:RESet (one unit, 2026-12-09 12:53, measurement ON, mode ADVanced, statistics ON before the reset): each read back or followed by a count, unit alive, error queue empty |
| advanced.statistics.reset_when_off | unverified | :MEASure:ADVanced:STATistics:RESet with statistics off, or in the same call as a statistics switch: never sent (observed only with statistics already ON for a while) |
| cursor.enable | verified | :CURSor OFF and :CURSor ON (one unit, 2026-12-09 13:22:40), read back; after ON the mode still read `MANual,X`; unit alive, error queue empty |
| cursor.positions | verified | X positions in `MANual,X` only (one unit, 2026-12-09 13:22:41): `:CURSor:X1 -2.00E-04` and `:CURSor:X2 3.00E-04` read back, `:CURSor:XDELta?` 5.00E-04; unit alive. The tool sets them only after reading the mode `MANual,X` with cursors ON |
| cursor.config | unverified | :CURSor:MODE, :AXIS, :SOURce1/2 and the Y positions (:Y1, :Y2): never sent |
| reference.config | unverified | :REF<r>:LABel/:DATA:SCALe/:POSition |
| reference.save | unverified | :REF<r>:DATA SAVE,<source> |
| mask_test.create | unverified | :MTESt:MASK:CREate <x>,<y> |
| mask_test.operate.other_state | unverified | :MTESt:OPERate with the mask test off, with the mask test switched on in the same call, or together with other mask test settings in the same call: never sent (observed alone, with the mask test already ON, switched on at the panel) |
| history.frame | verified | :HISTory:FRAMe 1, 24 and 48 (one unit, 2026-12-09 12:50), each read back and each followed by its own :HISTory:TIME?, history ON, acquisition stopped. Numeric: the driver accepts any positive integer; the unit had 48 frames and a frame above that was never sent |
| storage.save_setup | unverified | :SAVE:SETup INTernal,<n> |
| storage.recall_setup | unverified | :RECall:SETup INTernal,<n> |
| storage.save_waveform | unverified | :SAVE:BINary/CSV/REFerence to the internal local path |
| system.set_clock | verified | :SYSTem:DATE <YYYYMMDD> then :SYSTem:TIME <HHMMSS>: accepted, read back, health ok |
| system.self_calibrate | verified | :SYSTem:SELFCal (no argument, a set with no reply), once, every input open: accepted; the scope answered `*IDN?` again before 900 s (exact duration unknown), error queue empty, no setting changed. Only through sds_self_cal_start/finish |
| system.remote_state | verified | :SYSTem:REMote? and :SYSTem:TOUCh? answer ON/OFF (REMote read ON while the panel was dead; TOUCh read ON) |
| system.remote_release | verified | :SYSTem:REMote OFF, sent once while the lock read ON: accepted, read back OFF, error queue empty, panel and touch came back. Only through sds_release_panel |
| system.remote_on | withheld | :SYSTem:REMote ON was never sent (it locks the panel); refused by every tool and raw path |
| system.touch_set | withheld | :SYSTem:TOUCh <state> was never sent; refused by every tool and raw path |
| system.self_calibrate_status | withheld | :SYSTem:SELFCal? was NEVER sent (the guide blurs the command and query forms; the same header may start a second calibration): refused by every tool and raw path |
| display.clear_sweeps | unverified | :DISPlay:CLEar and :ACQuire:CSWeep |
| counter.config | unverified | :COUNter extras: totalizer, statistics, level |
| dvm.config | unverified | :DVM extras: hold, alarm, autorange |
| wavegen.config | unverified | C1:BSWV waveform, frequency, amplitude, offset |
| wavegen.output | unverified | C1:OUTP ON|OFF (any state, including OFF); needs confirm_output_load to switch on |
| query.advanced_value | verified | :MEASure:ADVanced:P<n>:VALue? answered a number in NR3 form (7.708E-04 on an open input) with measurement on, ADVanced mode, item on, source on; 2026-12-09 13:37 a number for each of the fifteen types on P3 and for FREQ on P4; a flat input (C1, type DUTY) answered `****`, returned as null with a note. Values were read on items 1-4 only; items 5-12 (and their :TYPE?, :SOUR1?, :SOUR2? state reads) are allowed by extension, never queried |
| query.advanced_value.other_type | unverified | an item whose measurement type is none of PKPK, OVSP, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID, DUTY (observed 2026-12-09: P3, P4 and P1/P2 at the panel): never queried |
| query.advanced_value.with_source2 | unverified | an item with a second source: never queried |
| query.advanced_statistics.when_off | unverified | :MEASure:ADVanced:P<n>:STATistics? with statistics off, for anything but P1 MEAN with P1 ON and of type PKPK: never sent (P1 MEAN answered the text OFF with P1 PKPK, 2026-12-09 12:53, one observation) |
| trigger.pulse.tlower.other_limit | unverified | :TRIGger:PULSe:TLOWer under limit LESSthan, or when the limit mode cannot be established before sending (a different trigger type selected in the same call without `limit`): never sent. Observed applied under INNer (13:38:32, 1.8e-4), GREATerthan (13:57:05, 1.5E-04) and OUTer (15:22:06, with the upper limit set first) |
| query.search_count.other_modes | unverified | :SEARch:COUNt? in a mode other than EDGE: never sent |
| query.advanced_statistics | verified | :MEASure:ADVanced:P<n>:STATistics? MEAN answered a number with more digits (8.93229E-04); 2026-12-09 12:53: MEAN on P1, P2, P3 and CURRent, MAXimum, MINimum, STDev, COUNt on P1 (PKPK) answered numbers; 13:37: MEAN for each of the fifteen types on P3, all six kinds on P3 (DUTY), MEAN and COUNt on P4 (FREQ); with statistics OFF, MEAN on P1 answered the text OFF (no hang) |
| query.cursor_values | verified | with cursors ON in mode `MANual,X` only (one unit, 2026-12-09): :CURSor:MODE?, SOURce1?, X1?, X2?, XDELta?, IXDelta? each answered once with the unit alive and the error queue empty. Y1?/Y2?/YDELta? answered `***` (not applicable in X mode; the tool returns null). Every cursor value query is preceded by an automatic `:CURSor?` read and not sent unless it answers ON |
| query.cursor_values.other_modes | unverified | cursor value queries in any mode other than `MANual,X` (track, measure, Y and XY manual), and :CURSor:SOURce2? in any mode (no reply and -200 in MANual,X, MANual,Y and MANual,XY, seven times 2026-12-09 12:13:36 to 15:20:32, the unit alive each time; it answered in TRACk and MEASure modes at 15:2x, per the probe log): the value queries were never observed answering in these modes, and no tool sends any of them (in any other mode the state read sends only the mode, and the value read is refused after the mode read). :CURSor:MITem? is not in this list: every send hung the unit (four single sends, three with cursors off and one with cursors ON in MANual,X, plus the 2026-12-07 sequence) and it is never sent by any path, set form included |
| query.mask_counts | verified | :MTESt:COUNt? with the mask test ON (one unit, 2026-12-09 12:55; the mask was made and the test switched on at the panel) answered `FAIL,0,PASS,0,TOTAL,0` with operate OFF and `FAIL,0,PASS,38,TOTAL,38` after :MTESt:OPERate ON (and again after OFF). With the mask test OFF it was NOT sent |
| query.search_count | verified | :SEARch:COUNt? answered an integer (0 on an open input) with search on, EDGE mode, source on |
| query.search_event | verified | :SEARch:EVENt? answered `1` (count 2) with search ON, mode EDGE and the acquisition STOPPED (one unit, 2026-12-09 12:54:07) |
| query.search_event.running | unverified | :SEARch:EVENt? with the acquisition running: never sent (the guide defines it with the acquisition stopped) |
| query.history_frame | verified | :HISTory:FRAMe? answered an integer with history on and the acquisition stopped |
| query.history_time | verified | :HISTory:TIME? answered `HH: MM: SS. uuuuuu` WITH spaces after the colons; the driver strips them |
| query.decode_result | verified | :DECode:BUS1:RESult? (one unit, 2026-12-09 13:06): UART on bus 1, format ASCii, 9600 baud, source C1, decode ON, bus ON, acquisition stopped, a real signal sending "SDS2"; answered `uart,rx,rx_err;` and `uart,tx,tx_err;` blocks with one `<char>,;` record per character. The code allows exactly that state (see the query.decode_result.* rows) |
| query.decode_result.other_bus | unverified | :DECode:BUS2:RESult?: never sent |
| query.decode_result.other_protocol | unverified | :DECode:BUS<n>:RESult? for a protocol other than UART: never sent |
| query.decode_result.other_format | unverified | :DECode:BUS<n>:RESult? with a number format other than ASCii: never sent |
| query.decode_result.running | unverified | :DECode:BUS<n>:RESult? with the acquisition running: never sent (the observed query was made with it stopped) |

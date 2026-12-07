# Setter status (generated)

Generated from `src/siglent_sds2354xhd/status.py` (`python -m siglent_sds2354xhd.status > docs/surface-status.md`);
a test keeps it in step. **verified**: sent live on this unit, read back, health check passed. **unverified**:
implemented from the programming guide, refused by every tool and raw path until verified. **known-hang**:
hung the instrument, never sent.

| Group | Setting | Status | Note |
|---|---|---|---|
| trigger.edge | coupling | unverified |  |
| trigger.edge | hldevent | unverified |  |
| trigger.edge | hldtime | unverified |  |
| trigger.edge | holdoff | unverified |  |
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
| trigger.slope | source | unverified |  |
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
| trigger.pulse | source | unverified |  |
| trigger.pulse | tlower | unverified |  |
| trigger.pulse | tupper | verified | accepted; the scope ignores it unless the limit mode uses it (read-back shows 2e-09) |
| trigger.video | fcnt | unverified |  |
| trigger.video | field | unverified |  |
| trigger.video | frate | unverified |  |
| trigger.video | interlace | unverified |  |
| trigger.video | lcnt | unverified |  |
| trigger.video | level | unverified |  |
| trigger.video | line | unverified |  |
| trigger.video | source | unverified |  |
| trigger.video | standard | unverified |  |
| trigger.video | sync | unverified |  |
| trigger.window | clevel | unverified |  |
| trigger.window | coupling | unverified |  |
| trigger.window | dlevel | unverified |  |
| trigger.window | hldevent | unverified |  |
| trigger.window | hldtime | unverified |  |
| trigger.window | hlevel | unverified |  |
| trigger.window | holdoff | unverified |  |
| trigger.window | hstart | unverified |  |
| trigger.window | llevel | unverified |  |
| trigger.window | nreject | unverified |  |
| trigger.window | source | unverified |  |
| trigger.window | type | unverified |  |
| trigger.interval | coupling | unverified |  |
| trigger.interval | hldevent | unverified |  |
| trigger.interval | hldtime | unverified |  |
| trigger.interval | holdoff | unverified |  |
| trigger.interval | hstart | unverified |  |
| trigger.interval | level | unverified |  |
| trigger.interval | limit | unverified |  |
| trigger.interval | nreject | unverified |  |
| trigger.interval | slope | unverified |  |
| trigger.interval | source | unverified |  |
| trigger.interval | tlower | unverified |  |
| trigger.interval | tupper | unverified |  |
| trigger.dropout | coupling | unverified |  |
| trigger.dropout | hldevent | unverified |  |
| trigger.dropout | hldtime | unverified |  |
| trigger.dropout | holdoff | unverified |  |
| trigger.dropout | hstart | unverified |  |
| trigger.dropout | level | unverified |  |
| trigger.dropout | nreject | unverified |  |
| trigger.dropout | slope | unverified |  |
| trigger.dropout | source | unverified |  |
| trigger.dropout | time | unverified |  |
| trigger.dropout | type | unverified |  |
| trigger.runt | coupling | unverified |  |
| trigger.runt | hldevent | unverified |  |
| trigger.runt | hldtime | unverified |  |
| trigger.runt | hlevel | unverified |  |
| trigger.runt | holdoff | unverified |  |
| trigger.runt | hstart | unverified |  |
| trigger.runt | limit | unverified |  |
| trigger.runt | llevel | unverified |  |
| trigger.runt | nreject | unverified |  |
| trigger.runt | polarity | unverified |  |
| trigger.runt | source | unverified |  |
| trigger.runt | tlower | unverified |  |
| trigger.runt | tupper | unverified |  |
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
| trigger.qualified | elevel | unverified |  |
| trigger.qualified | eslope | unverified |  |
| trigger.qualified | esource | unverified |  |
| trigger.qualified | limit | unverified |  |
| trigger.qualified | qlevel | unverified |  |
| trigger.qualified | qsource | unverified |  |
| trigger.qualified | tlower | unverified |  |
| trigger.qualified | tupper | unverified |  |
| trigger.qualified | type | unverified |  |
| trigger.nedge | source | unverified |  |
| trigger.nedge | slope | unverified |  |
| trigger.nedge | idle | unverified |  |
| trigger.nedge | edge | unverified |  |
| trigger.nedge | level | unverified |  |
| trigger.nedge | holdoff | unverified |  |
| trigger.nedge | hldtime | unverified |  |
| trigger.nedge | hldevent | unverified |  |
| trigger.nedge | hstart | unverified |  |
| trigger.nedge | nreject | unverified |  |
| trigger.delay | source | known-hang |  |
| trigger.delay | source2 | unverified |  |
| trigger.delay | slope | unverified |  |
| trigger.delay | slope2 | unverified |  |
| trigger.delay | level | unverified |  |
| trigger.delay | level2 | unverified |  |
| trigger.delay | limit | unverified |  |
| trigger.delay | tupper | unverified |  |
| trigger.delay | tlower | unverified |  |
| trigger.shold | type | unverified |  |
| trigger.shold | csource | unverified |  |
| trigger.shold | cthreshold | unverified |  |
| trigger.shold | slope | unverified |  |
| trigger.shold | dsource | unverified |  |
| trigger.shold | dthreshold | unverified |  |
| trigger.shold | level | unverified |  |
| trigger.shold | limit | unverified |  |
| trigger.shold | tupper | unverified |  |
| trigger.shold | tlower | unverified |  |
| trigger.iic | address | unverified |  |
| trigger.iic | alength | unverified |  |
| trigger.iic | condition | unverified |  |
| trigger.iic | dat2 | unverified |  |
| trigger.iic | data | unverified |  |
| trigger.iic | dlength | unverified |  |
| trigger.iic | limit | unverified |  |
| trigger.iic | rwbit | unverified |  |
| trigger.iic | sclsource | unverified |  |
| trigger.iic | sclthreshold | unverified |  |
| trigger.iic | sdasource | unverified |  |
| trigger.iic | sdathreshold | unverified |  |
| trigger.spi | bitorder | unverified |  |
| trigger.spi | clksource | unverified |  |
| trigger.spi | clkthreshold | unverified |  |
| trigger.spi | cssource | unverified |  |
| trigger.spi | csthreshold | unverified |  |
| trigger.spi | cstype | unverified |  |
| trigger.spi | data | unverified |  |
| trigger.spi | dlength | unverified |  |
| trigger.spi | latchedge | unverified |  |
| trigger.spi | misosource | unverified |  |
| trigger.spi | misothreshold | unverified |  |
| trigger.spi | mosisource | unverified |  |
| trigger.spi | mosithreshold | unverified |  |
| trigger.spi | ncssource | unverified |  |
| trigger.spi | ncsthreshold | unverified |  |
| trigger.spi | ttype | unverified |  |
| trigger.uart | baud | unverified |  |
| trigger.uart | bitorder | unverified |  |
| trigger.uart | condition | unverified |  |
| trigger.uart | data | unverified |  |
| trigger.uart | dlength | unverified |  |
| trigger.uart | idle | unverified |  |
| trigger.uart | limit | unverified |  |
| trigger.uart | parity | unverified |  |
| trigger.uart | rxsource | unverified |  |
| trigger.uart | rxthreshold | unverified |  |
| trigger.uart | stop | unverified |  |
| trigger.uart | ttype | unverified |  |
| trigger.uart | txsource | unverified |  |
| trigger.uart | txthreshold | unverified |  |
| trigger.lin | baud | unverified |  |
| trigger.lin | condition | unverified |  |
| trigger.lin | dat2 | unverified |  |
| trigger.lin | data | unverified |  |
| trigger.lin | error_checksum | unverified |  |
| trigger.lin | error_dlength | unverified |  |
| trigger.lin | error_id | unverified |  |
| trigger.lin | error_parity | unverified |  |
| trigger.lin | error_sync | unverified |  |
| trigger.lin | id | unverified |  |
| trigger.lin | source | unverified |  |
| trigger.lin | standard | unverified |  |
| trigger.lin | threshold | unverified |  |
| trigger.can | baud | unverified |  |
| trigger.can | condition | unverified |  |
| trigger.can | dat2 | unverified |  |
| trigger.can | data | unverified |  |
| trigger.can | id | unverified |  |
| trigger.can | idlength | unverified |  |
| trigger.can | source | unverified |  |
| trigger.can | threshold | unverified |  |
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
| decode.uart | baud | unverified |  |
| decode.uart | bitorder | unverified |  |
| decode.uart | dlength | unverified |  |
| decode.uart | idle | unverified |  |
| decode.uart | parity | unverified |  |
| decode.uart | rxsource | unverified |  |
| decode.uart | rxthreshold | unverified |  |
| decode.uart | stop | unverified |  |
| decode.uart | txsource | unverified |  |
| decode.uart | txthreshold | unverified |  |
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
| decode.bus | format | unverified |  |
| decode.bus | protocol | unverified |  |
| search.edge | source | verified | verified with a same-value write only (C1); written with search off |
| search.edge | slope | verified |  |
| search.edge | level | verified | verified with a same-value write only (0 V); written with search off |
| search.slope | source | unverified |  |
| search.slope | slope | unverified |  |
| search.slope | hlevel | unverified |  |
| search.slope | llevel | unverified |  |
| search.slope | limit | unverified |  |
| search.slope | tupper | unverified |  |
| search.slope | tlower | unverified |  |
| search.pulse | source | unverified |  |
| search.pulse | polarity | unverified |  |
| search.pulse | level | unverified |  |
| search.pulse | limit | unverified |  |
| search.pulse | tupper | unverified |  |
| search.pulse | tlower | unverified |  |
| search.interval | source | unverified |  |
| search.interval | slope | unverified |  |
| search.interval | level | unverified |  |
| search.interval | limit | unverified |  |
| search.interval | tupper | unverified |  |
| search.interval | tlower | unverified |  |
| search.runt | source | unverified |  |
| search.runt | polarity | unverified |  |
| search.runt | hlevel | unverified |  |
| search.runt | llevel | unverified |  |
| search.runt | limit | unverified |  |
| search.runt | tupper | unverified |  |
| search.runt | tlower | unverified |  |
| function | average_num | unverified |  |
| function | diff_dx | unverified |  |
| function | eres_bits | unverified |  |
| function | fft_autoset | unverified |  |
| function | fft_hcenter | unverified |  |
| function | fft_span | unverified |  |
| function | fft_load | unverified |  |
| function | fft_mode | unverified |  |
| function | fft_points | unverified |  |
| function | fft_reset | unverified |  |
| function | fft_rlevel | unverified |  |
| function | fft_scale | unverified |  |
| function | fft_search | unverified |  |
| function | fft_search_excursion | unverified |  |
| function | fft_search_mon | unverified |  |
| function | fft_search_porder | unverified |  |
| function | fft_search_table | unverified |  |
| function | fft_search_table_delta | unverified |  |
| function | fft_search_table_frequency | unverified |  |
| function | fft_search_threshold | unverified |  |
| function | fft_unit | unverified |  |
| function | fft_window | unverified |  |
| function | filter_type | unverified |  |
| function | integrate_gate | unverified |  |
| function | integrate_offset | unverified |  |
| function | interpolate_coef | unverified |  |
| function | invert | unverified |  |
| function | label | unverified |  |
| function | label_text | unverified |  |
| function | maxhold_sweeps | unverified |  |
| function | minhold_sweeps | unverified |  |
| function | operation | unverified | NOT verified: `:FUNCtion1:OPERation FFT` was accepted but read back ADD while F1 was off (ignored until the function is on) |
| function | position | unverified |  |
| function | scale | unverified |  |
| function | source1 | unverified |  |
| function | source2 | unverified |  |
| measure | astrategy | verified |  |
| measure | astrategy_base | unverified |  |
| measure | astrategy_top | unverified |  |
| measure | gate | unverified | accepted without error but read back OFF after ON (ignored in the default state): not verified |
| measure | gate_ga | unverified |  |
| measure | gate_gb | unverified |  |
| measure | mode | unverified |  |
| measure | rdisplay | verified |  |
| measure | threshold_source | verified | verified with a same-value write only (C1) |
| measure | threshold_type | verified |  |
| measure | threshold_absolute | unverified |  |
| measure | threshold_percent | unverified |  |
| measure.adv | statistics | unverified |  |
| measure.adv | style | unverified |  |
| display | axis | verified |  |
| display | axis_mode | verified |  |
| display | axis_position | verified |  |
| display | backlight | unverified |  |
| display | clear | unverified |  |
| display | color | verified |  |
| display | graticule | verified | verified with a same-value write only (40) |
| display | gridstyle | verified |  |
| display | hidemenu | unverified |  |
| display | intensity | verified | verified with a same-value write only (50) |
| display | menu | verified |  |
| display | menu_hide | verified |  |
| display | persistence | verified | verified with a same-value write only (OFF) |
| display | transparence | verified | verified with a same-value write only (80) |
| display | type | verified |  |
| mtest | function_buzzer | unverified | accepted without error but read back OFF after ON (ignored while mask test is off): not verified |
| mtest | function_cof | unverified | ON rejected with -200 (Execution error) in the default state (mask test off): nothing changed; not verified |
| mtest | function_fth | unverified |  |
| mtest | function_sof | unverified |  |
| mtest | idisplay | unverified | accepted, read back unchanged (ignored while mask test is off): not verified |
| mtest | operate | unverified |  |
| mtest | reset | unverified |  |
| mtest | source | verified | verified with a same-value write only (C1) |
| mtest | type | verified |  |
| counter | level | verified | verified with a same-value write only (0 V) |
| counter | mode | verified |  |
| counter | source | verified | verified with a same-value write only (C1) |
| counter | statistics | verified |  |
| counter | statistics_reset | unverified |  |
| counter | totalizer_gate | unverified |  |
| counter | totalizer_gate_level | unverified |  |
| counter | totalizer_gate_slope | unverified |  |
| counter | totalizer_gate_type | unverified |  |
| counter | totalizer_reset | unverified |  |
| counter | totalizer_slope | unverified |  |
| dvm | alarm | unverified | accepted, read back unchanged (ignored while the DVM is off): not verified |
| dvm | arange | unverified | accepted, read back unchanged (ignored while the DVM is off): not verified |
| dvm | hold | unverified | accepted, read back unchanged (ignored while the DVM is off): not verified |
| dvm | mode | verified |  |
| dvm | source | verified | verified with a same-value write only (C1) |
| digital | active | unverified |  |
| digital | height | unverified |  |
| digital | position | unverified |  |
| digital | skew | unverified |  |
| system | buzzer | verified |  |
| system | ssaver | verified |  |
| history | interval | verified | verified with a same-value write only (1e-06) |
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
| search | mode | unverified | NOT verified: `:SEARch:MODE SLOPe` was accepted but read back EDGE while search was off (ignored) |
| search | copy | unverified |  |

| Command | Status | Note |
|---|---|---|
| trigger.type | verified | all 22 types accepted and read back |
| decode.enable | unverified | :DECode:BUS<n> ON|OFF |
| decode.list_view | unverified | :DECode:LIST OFF|D1|D2 |
| math.enable | unverified | :FUNCtion<n> ON|OFF |
| mask_test.enable | unverified | :MTESt ON|OFF |
| history.enable | unverified | :HISTory ON|OFF |
| digital.enable | unverified | :DIGital ON|OFF |
| search.enable | unverified | :SEARch ON|OFF |
| advanced.config | unverified | :MEASure:ADVanced:P<n> and its TYPE/SOURce1/SOURce2 |
| advanced.statistics | unverified | :MEASure:ADVanced:STATistics ON|OFF and :RESet |
| cursor.config | unverified | :CURSor ON|OFF, :MODE, :SOURce1/2, :X1.. (tested last) |
| reference.config | unverified | :REF<r>:LABel/:DATA:SCALe/:POSition |
| reference.save | unverified | :REF<r>:DATA SAVE,<source> |
| mask_test.create | unverified | :MTESt:MASK:CREate <x>,<y> |
| history.frame | unverified | :HISTory:FRAMe <n> |
| storage.save_setup | unverified | :SAVE:SETup INTernal,<n> |
| storage.recall_setup | unverified | :RECall:SETup INTernal,<n> |
| storage.save_waveform | unverified | :SAVE:BINary/CSV/REFerence to the internal local path |
| system.set_clock | verified | :SYSTem:DATE <YYYYMMDD> then :SYSTem:TIME <HHMMSS>: accepted, read back, health ok |
| system.self_calibrate | withheld | :SYSTem:SELFCal: refused by every tool until approved; never run, never queried |
| display.clear_sweeps | unverified | :DISPlay:CLEar and :ACQuire:CSWeep |
| counter.config | unverified | :COUNter extras: totalizer, statistics, level |
| dvm.config | unverified | :DVM extras: hold, alarm, autorange |
| wavegen.config | unverified | C1:BSWV waveform, frequency, amplitude, offset |
| wavegen.output | unverified | C1:OUTP ON|OFF (any state, including OFF); needs confirm_output_load to switch on |
| query.advanced_value | unverified | :MEASure:ADVanced:P<n>:VALue? |
| query.advanced_statistics | unverified | :MEASure:ADVanced:P<n>:STATistics? <type> |
| query.cursor_values | unverified | :CURSor:X1?/X2?/XDELta?/Y1?/Y2?/YDELta? (tested last; IXDelta?/MITem? never) |
| query.mask_counts | unverified | :MTESt:COUNt? |
| query.search_results | unverified | :SEARch:COUNt? and :SEARch:EVENt? |
| query.history_frame | unverified | :HISTory:FRAMe? |
| query.history_time | unverified | :HISTory:TIME? |
| query.decode_result | unverified | :DECode:BUS<n>:RESult? |

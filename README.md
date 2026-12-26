# sds2354xhd

Python driver, command-line tool and MCP server for the Siglent SDS2354X HD
oscilloscope (4 channels, 350 MHz, 12-bit), over USB or over the scope's LAN socket, whichever
it is connected by (see "USB or LAN" below). Pure USBTMC through
libusb (pyusb + `libusb-package`): no VISA install, aimed at macOS, where there
is no kernel USBTMC driver (and Linux).

Status: alpha. A first live session on one unit exercised the transport, the sync, the
read-only tools, BYTE and WORD waveforms up to 20 Mpts, a screenshot, the channel, timebase,
acquisition and trigger setters, run control, DVM, counter, measure, autoset, `*RST` and recall
default; later sessions on the same unit covered more (which settings were verified:
[docs/surface-status.md](docs/surface-status.md)). Sequence-mode frames were not tried. The tests run
offline against a fake scope and a fake USB device that model what was measured. See
[docs/protocol-notes.md](docs/protocol-notes.md), "Not yet verified on
hardware".

**Read this before using it on a real scope:** on the unit this was built on (one unit, one
firmware), a single `:CURSor:MITem?` hung the whole SCPI processor (the display froze, the
front panel died, and only a forced power-off recovered it; every time it was sent: four
single sends, three with cursors off and one with cursors on, and the USB abort did not help). The driver never sends it,
in any cursor state. It also reads `:CURSor?` itself before every other cursor value query it
sends and sends nothing unless cursors are on (with cursors off such a query only gets no reply and an execution
error): automatic, nothing to confirm, no way to
switch it off; the raw path carries no cursor value query at all. That is the only command known to hang the unit: every
other off-feature or not-applicable query that was tried answered a stale or empty value, or got no reply plus an execution
error (-200) and the unit answered afterwards (reported as what was observed, not as a hang and not as a diagnosis: if the unit was
just powered on, wait and try again); the tools report such a feature as off.
Raw queries are allow-listed, and a scope that stops answering (silence on the follow-up checks too)
is reported once and then left alone (a busy scope is given time first). See
[docs/safety.md](docs/safety.md).

## Install

```
uv sync                        # driver, CLI, MCP SDK and tests
uv sync --no-dev --extra mcp   # the MCP server for a non-development install
```

A plain `uv run` installs the development group again: after the second line use `uv run --no-dev --extra mcp`, or the programs in
`.venv/bin`.

Linux needs a udev rule that lets your user open `0xf4ec:0x100c`.

## CLI

```
uv run sds2354xhd devices
uv run sds2354xhd idn
uv run sds2354xhd status
uv run sds2354xhd screenshot -o screen.png
uv run sds2354xhd waveform C1 --points 20000 -o c1.csv
uv run sds2354xhd raw ":TIM:SCAL?"
uv run sds2354xhd errors          # pop the scope's error queue until it is empty
uv run sds2354xhd release-panel   # give the front panel back if the remote lock is on
```

`self-cal` and `self-cal-finish` run and close out a self-calibration (USB only; every input disconnected; read
docs/safety.md first). `uv run sds2354xhd <command> --help` lists each command's options; `--serial`, `--transport`,
`--host`, `--port` and `--timeout` go before the command.

Output files go inside the data directory (`SDS2354XHD_DATA_DIR`, default a
`sds2354xhd` directory under the system temp directory); other paths are refused,
and an existing file is replaced only with `--overwrite` (the MCP tools never replace a file; the check is made before anything is sent to the scope).

A waveform fetch is never sent to an acquisition that does not read stopped: on the one unit tried, reading a running one
left it unable to acquire until a power cycle. `waveform` stops a running AUTO or
NORMal acquisition, reads, and sets it running again (`--stop` leaves it stopped); a
single armed and waiting, a forced trigger, roll, sequence mode or a trigger status the driver does not know is refused
before anything is sent; no waveform command goes out unless the status reads stopped at that moment, and that includes `raw`
(docs/protocol-notes.md, "Dead acquisition").

Ctrl-C (SIGINT) and SIGTERM end a command in order: the session is closed and recorded as
interrupted, nothing more is sent to the scope (an acquisition the command had stopped stays
stopped; `status` says so), and the exit status is 130 or 143. A signal during a pending read
is acted on when the read returns (usually at most its timeout later; the patient read that closes out a
self-calibration can last up to its deadline). A second signal does not shorten a wait; only SIGKILL ends the
process at once. A signal that was ignored when the command started stays ignored. See docs/safety.md, "Signals".

## USB or LAN

By default nothing has to be said about how the scope is connected. Each session (for the MCP server: each tool call) takes the
scope on USB if there is one, and otherwise finds it on the network, so the cable can be moved without restarting or
re-registering anything. `sds_identify` (CLI `idn`) reports `transport` and `selected_by`.

| Setting | What is used |
|---|---|
| nothing (`auto`) | USB; if no matching scope is on USB, the LAN scope found by discovery |
| `--transport usb` / `SDS2354XHD_TRANSPORT=usb` | USB only |
| `--transport lan` / `SDS2354XHD_TRANSPORT=lan` | discovery on the network only |
| `--host NAME` (CLI) / `SDS2354XHD_HOST=NAME` (MCP server) | the LAN socket of that host only (a name or an address; `--port`, `SDS2354XHD_PORT`) |

A port applies to a named host (`--port`, `SDS2354XHD_PORT`) and, from the CLI and the library, to the default name
`SDS2354XHD.local`. It is ignored over USB (with `--transport usb` a warning says so) and for a unit found by mDNS, whose
announced port is used.

A scope that is on USB but cannot be opened is an error, not a reason to try the network. A host together with `usb` is refused.

**Discovery.** The scope announces itself by mDNS (Bonjour): service `_scpi-raw._tcp` (and `_lxi._tcp`), port 5025, host name
`SDS2354XHD.local`, with the model and serial number in the TXT record. The driver browses `_scpi-raw._tcp` for up to 3 s (waited for at most 5 s) and
accepts only an SDS2354X HD (with the serial of `SDS2354XHD_SERIAL` / `--serial` if set); several without a serial are listed
and none is picked. If none answers, `SDS2354XHD.local` is tried once through the system resolver. The MCP server remembers the
address that worked; after a failure to open the link there it drops it and browses again (in the same call if it could not
connect or found something else there, otherwise on the next call). mDNS stays on one network segment (across subnets,
name the host), and macOS may deny a program Local Network access (System Settings > Privacy & Security > Local Network), which
shows as "nothing found".

## The LAN socket

The scope serves raw SCPI on TCP port 5025. It is a second way to carry the same bytes: every guard, gate and refusal of the driver applies unchanged
(docs/safety.md, "The LAN socket"), and the commands sent are the same text as over USB, except the waveform byte order pointer (`:WAV:BYT`: over LAN it is written only when the order the unit reports differs, and read back; see below).

```
uv run sds2354xhd --host 192.0.2.10 idn                # CLI (--port for another port; --timeout as usual)
SDS2354XHD_HOST=192.0.2.10 uv run sds2354xhd-mcp        # MCP server (SDS2354XHD_PORT for another port)
```

```python
with connect(host="192.0.2.10") as scope:               # port 5025 unless port= is given
    print(scope.identify())
```

- The first thing sent is `*IDN?`; the reply must be an SDS2354X HD (and match `SDS2354XHD_SERIAL` / `--serial` when one is set), or the connection is closed and refused.
- The scope serves ONE network client at a time and leaves any other connection waiting in silence. The same lock file as USB is taken first, so the CLI, the MCP server,
  USB and LAN on this machine cannot collide; a client on another machine can, and then the first exchange gets no reply (the error says so and closes the socket).
- The SCPI port has no authentication and sends plain text: use it on a trusted network only. Nothing network-related is configurable through the driver beyond host, port and
  timeout (the `:SYSTem:COMMunicate` setters are refused on every path).
- Silence on the first exchange of the MCP server's LAN session is latched like a hang until `sds_health_check` passes. A reply that comes late is kept by TCP (not lost, as over USB):
  the driver re-aligns with two different `*ESE` tokens before it sends anything else (docs/safety.md).
- Decode results over LAN: `sds_decode_result` is read over the socket for bus 1 UART, IIC, SPI, CAN, LIN, Manchester, SENT, I2S, CAN FD and FlexRay and for bus 2 UART (parity NONE), IIC, SPI and CAN (the end of the reply is found with a sentinel `*IDN?` sent behind the query; the LAN reply was byte-identical to USB in the 2026-12-11 trials); the other pairs (bus 2 LIN, I2S, Manchester, SENT, CAN FD and FlexRay, and MIL-STD-1553) are refused over LAN with the result query not sent (read them over USB).
- Refused over LAN (the refused command is not sent): the self-calibration, and the decode results named above. Waveform fetches use the same code as on USB, with a LAN branch for the byte order pointer, and were run over LAN on the instrument on 2026-12-10 (on one stopped capture the BYTE and WORD sample arrays were identical over LAN and USB, the unit reporting LSB; the MSB branch was never exercised; over LAN the byte order
  write `:WAV:BYT` is sent only when the order the unit reports differs from the one wanted). See docs/protocol-notes.md, "LAN socket" and "Waveform fetch over LAN".

## MCP server

`sds2354xhd-mcp` speaks MCP over stdio and opens the scope per tool call. Tools
are named `sds_*`; see [docs/mcp-tools.md](docs/mcp-tools.md) and
[docs/safety.md](docs/safety.md). Waveforms are saved to files and returned as
summary statistics, never as raw samples. On SIGINT or SIGTERM the server abandons the call
in flight at its next checkpoint (between two exchanges with the scope) and exits (status 130 or 143)
without waiting for the client to close stdin; it releases the scope once the call reaches that checkpoint. Some waits
remain long (a read's timeout, a liveness check already under way, the cross-process lock wait of up to 20 s, the
self-calibration close-out read up to its deadline; the list is in docs/safety.md, "Signals"); a second signal does not
shorten them, only SIGKILL does.

## Library

```python
from siglent_sds2354xhd.scope import connect

with connect() as scope:
    print(scope.identify())
    wf = scope.fetch_waveform("C1", width="BYTE")
    print(wf.stats(), wf.sample_rate)
```

## Environment

| Variable | Meaning |
|---|---|
| `SDS2354XHD_SERIAL` | the unit's serial number (needed only when several scopes are found; several matches are refused): the USB serial, the serial announced by mDNS, and the one in the `*IDN?` reply |
| `SDS2354XHD_TRANSPORT` | CLI and MCP server: `auto` (default), `usb` or `lan` (see "USB or LAN") |
| `SDS2354XHD_HOST` | MCP server only: use the scope's LAN socket at this host, nothing else |
| `SDS2354XHD_PORT` | MCP server only: the TCP port for `SDS2354XHD_HOST` (default 5025) |
| `SDS2354XHD_LOCK` | cross-process lock file (default `/tmp/sds2354xhd.lock`) |
| `SDS2354XHD_DATA_DIR` | the only place captured data is written |
| `SDS2354XHD_SYNC` | session sync method: `auto` (default), `ese` or `idn` (see docs/protocol-notes.md) |
| `SDS2354XHD_DEBUG_REMOTE` | debugging: `1` (stderr) or a file path logs the remote lock at session open and close (docs/safety.md, "The remote lock") |

## Design notes

- `transport.py`: abstract `Transport` plus a hand-written, tag-checked USBTMC
  transport with chunked multi-transfer reads (packet-aware, so a reply that
  ends exactly on a packet boundary needs no zero-length packet), per-call
  timeouts, a distinct `NoReply` for the firmware's silent unknown queries
  (followed by a USBTMC abort and `clear_halt`) and an flock held while open.
  `SocketTransport` is the LAN twin: the same flock first, then TCP 5025, an `*IDN?` identity check, and replies framed by their own shape (LF, declared block
  length, PNG chunks) because TCP has no end-of-message.
- `scope.py`: typed methods; replies like `1.00E-06`, `ONEMeg`, `0,"No error"`;
  definite-length blocks parsed by their declared length; every setter drains
  the error queue and raises what the scope reported; an unresponsive scope
  raises `InstrumentUnresponsive` and the object then refuses to send anything.
- **No numpy.** The conversions are linear and the statistics are computed on
  the integer codes with C-level builtins and scaled analytically, so the
  dependency list stays at pyusb, libusb-package and zeroconf (the mDNS browse). Waveform files are CSV or
  `.npy` (written without numpy) plus a `<file>.json` sidecar.
- First live session (see docs/protocol-notes.md, "Measured on hardware"): the sync default is
  the `*ESE` token (about 130 ms per session, 1 ms per command), the bulk-IN endpoint delivers
  64-byte reads (a 20 Mpt BYTE record takes 33 s, about 0.6 MB/s), and the setters were all
  accepted and read back on a real unit.
- Tests (`uv run pytest`) run offline against a fake scope and a fake USB
  device. The fake's `:WAV:PRE?` reply is the descriptor captured from the real
  instrument, and it models the hang.

## Licence

MIT, see [LICENSE](LICENSE).

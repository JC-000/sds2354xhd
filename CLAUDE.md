# sds2354xhd

Python driver, CLI and MCP server for the Siglent SDS2354X HD oscilloscope over
USB (USBTMC via libusb). README.md covers usage. Read docs/protocol-notes.md
(what the hardware does, and what is not yet verified) and docs/safety.md before
changing `src/siglent_sds2354xhd/scope.py`, `transport.py` or `safety.py`; keep
docs/safety.md, docs/mcp-tools.md and the MCP tool docstrings in step with the code.

Machine-specific notes (this bench's scope serial, addresses, handoff notes)
belong in `CLAUDE.local.md`, which is not committed.

## Rules

- Do not invent instrument behaviour. A command or field the hardware probe did
  not verify is implemented from the programming guide and marked `TODO-VERIFY`
  in the code, with a line in docs/protocol-notes.md.
- A cursor value query with cursors OFF hangs the scope's whole SCPI processor,
  display and front panel included, until it is forcibly powered off (one
  `:CURSor:MITem?` did it, 3 of 3 times; abort and USB unplug do not help).
  `Scope.query` reads `:CURSor?` itself before every cursor value query and
  refuses unless exactly ON: automatic, no flag; never add a bypass. The raw path has
  no cursor value query (only `:CURSor?`, `TAGStyle?`, `XREFerence?`, `YREFerence?`);
  `query`, `_query_bytes` and `_send` refuse text that is not one printable-ASCII line,
  and `_send` refuses a `?` anywhere, quoted or not (one named exemption: the self-cal
  close-out `*IDN?`); `query` and `_query_bytes` refuse any `;`; `quote()` refuses `;`, `?`,
  `'` and `"` (whether the firmware honours quotes is unknown, never test it live); the
  cursor matcher also catches the older `CRVA`/`CRMS`/`CRST`/`CRAU`/`CURSOR_` names.
  Five other off-feature value queries (DVM, counter, simple and advanced measurement
  value, edge level under trigger type PULSe) answered zeros and did not hang; the
  never-tried ones (statistics, mask, search, history, decode results, a DVM/counter
  source channel that is off, edge level under other types) keep an automatic check.
  Never add raw queries beyond the allow-list in `safety.py`; if a scope stops
  answering, stop and tell the user (do not retry). Selecting an off channel as the
  waveform source switches it on: check it is on first. docs/safety.md has the rules.
- Unknown queries get no reply and cost a full timeout, then `-113` in the error
  queue. That is expected, not a dead link; avoid sending them.
- Go through the driver (it holds `/tmp/sds2354xhd.lock`), not raw pyusb, so the
  CLI and the MCP server cannot collide. One command in flight at a time.
- Never select 50 ohm input (about 5 Vrms limit) unless the user confirmed the
  source. Never send firmware, storage, network, reboot or reset commands
  casually; the raw allow-list and the confirm flags exist for that. Every session syncs the
  reply stream first (`Scope.sync`); do not bypass `connect()`.
- A tool or raw path may only send a set command that was verified live on this unit
  (`src/siglent_sds2354xhd/status.py`, generated docs/surface-status.md). `:TRIGger:PATTern:INPut` hung the
  instrument (a SET of a 20-value X/L/H list: USB writes then timed out); `:TRIGger:DELay:SOURce` takes
  the same list and is denied by analogy, it was never sent as a set (docs/protocol-notes.md, "Second
  event"): never send either. Live
  checks of a new setter: syntax against the guide and the shape of its query reply first, one at a time,
  `*IDN?` after each.
- Signal handlers (SIGINT, SIGTERM) exist only in the entry points (`cli.main`, `mcp_server.main`), in the main thread, via
  `signals.py`; never install one in the library; a signal that was SIG_IGN stays ignored. A handler only raises in the main thread,
  or sets a flag and starts the stop thread, and never writes to the scope; the MCP server's call stops at a checkpoint at the start
  of an exchange (`Scope._guard`, the top of `Scope.sync`, a missed reply), never inside one (docs/safety.md, "Signals").
- Never fetch waveform data from a running acquisition: it left the unit unable to acquire until a power cycle (4 of 4, one unit). The driver
  stops first (AUTO/NORMal; any other running state is refused), and no `:WAV:` command goes out, typed or raw, unless `:TRIG:STAT?` reads a known
  stopped status at that moment (read again before `:WAV:MAXP?`, the pointer settings, `:WAV:PRE?`, every data page and the pointer restore; the run goes out only
  if it reads stopped right before it; an unknown status is refused); keep it so
  (docs/protocol-notes.md, "Dead acquisition").
- Changing settings alters what the user sees: read state first, leave the
  instrument as found unless asked.
- No serial numbers, IP or MAC addresses, usernames or machine paths in
  committed files (tests use a fake serial).

## Checks

`uv run pytest` (offline, against a fake scope that models the probe findings:
silent unknown queries, `#9`/`#5` blocks with the double LF, raw PNG). No lint or
type tooling is configured.

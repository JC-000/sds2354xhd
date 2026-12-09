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
- A value, result or cursor query for a feature that is switched off can hang
  the scope's whole SCPI processor, display and front panel included, until it
  is forcibly powered off (observed with cursors; a USB unplug does not help). Confirm the feature is on before any value query; never add raw
  queries beyond the allow-list in `safety.py`; if a scope stops answering,
  stop and tell the user (do not retry). Selecting an off channel as the waveform
  source switches it on: check it is on first. docs/safety.md has the rules.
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
- Changing settings alters what the user sees: read state first, leave the
  instrument as found unless asked.
- No serial numbers, IP or MAC addresses, usernames or machine paths in
  committed files (tests use a fake serial).

## Checks

`uv run pytest` (offline, against a fake scope that models the probe findings:
silent unknown queries, `#9`/`#5` blocks with the double LF, raw PNG). No lint or
type tooling is configured.

"""Exception types shared by the transport, the driver and the front ends."""

from __future__ import annotations


class SdsError(Exception):
    """Base class for everything this package raises on purpose."""


class TransportError(SdsError):
    """The scope could not be reached, or the link failed."""


class WriteTimeout(TransportError):
    """A USB bulk-OUT write timed out: the instrument stopped accepting commands at the USB level. Seen
    after a list-valued trigger setter hung the unit (docs/protocol-notes.md, "second hang class")."""


class NoReply(TransportError):
    """A query got no answer. This firmware stays silent on queries it does not
    recognise (and logs -113 in its error queue), so every misspelt query costs
    a full timeout. `errors` holds whatever the error queue said afterwards."""

    def __init__(self, message: str, errors: list | None = None):
        super().__init__(message)
        self.errors = errors or []


class BlockError(SdsError):
    """A binary block reply was malformed or truncated."""


class ScopeError(SdsError):
    """The scope answered, but not as expected, or a request was invalid."""


class CommandRejected(ScopeError):
    """The scope queued errors after a command. `errors` is a list of ScpiError."""

    def __init__(self, command: str, errors: list):
        self.command = command
        self.errors = errors
        detail = "; ".join(f"{e.code}: {e.message}" for e in errors)
        super().__init__(f"the scope rejected {command!r}: {detail}")


class NotAllowed(ScopeError):
    """The request is refused by the safety rules (deny-list or 50 ohm guard)."""


class NotConfirmed(NotAllowed):
    """A destructive request was made without the explicit confirmation flag."""


class InstrumentUnresponsive(TransportError):
    """The scope's SCPI processor is not answering anything: not the query, not
    the error queue, not `*IDN?`. Do not retry or try other spellings: on
    this unit a cursor value query with cursors off has hung it (display frozen,
    front panel dead) until it was forcibly powered off."""


def with_notes(e: BaseException) -> str:
    """The message of `e` followed by the notes the driver attached to it (what a failed restore left changed): the CLI and the MCP
    server show only one string, and the notes must not be lost there."""
    return str(e) + "".join(f" [{n}]" for n in getattr(e, "__notes__", ()))


# ---- what to tell the user when the scope stops answering: ONE place (two distinct states have been observed)
# State (b) was recovered ONCE by unplugging and replugging the USB cable at the scope (no power-cycle), after more than
# an hour of write timeouts; waiting alone did not recover it. One observation: update if that changes.
USB_STUCK_RECOVERY = ("a USB cable unplug and replug at the scope (no power-cycle), which recovered it once after more "
                      "than an hour of write timeouts; waiting alone did not")


def hang_guidance() -> str:
    """Two different states have been seen on this unit; the message says how to tell them apart."""
    return ("Treat it as hung: do not retry and send nothing else. Two states have been observed on this unit: (a) the display and clock "
            "are frozen and the front panel is dead: only a forced power-off (holding the power button) recovered it, "
            "a USB unplug did not; (b) the front panel still works but USB writes time out: the USB interface is "
            f"stuck, and recovery for this state is {USB_STUCK_RECOVERY}. Ask the owner which one it is. Settings are "
            "kept either way. After recovery run sds_health_check.")

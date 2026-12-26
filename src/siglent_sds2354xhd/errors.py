"""Exception types shared by the transport, the driver and the front ends."""

from __future__ import annotations


class SdsError(Exception):
    """Base class for everything this package raises on purpose."""


class TransportError(SdsError):
    """The scope could not be reached, or the link failed."""


class WriteTimeout(TransportError):
    """A USB bulk-OUT write timed out: the instrument stopped accepting commands at the USB level. Seen
    after a list-valued trigger setter hung the unit (docs/protocol-notes.md, "second hang class")."""


class LanSilent(TransportError):
    """The first exchange of a LAN session (`*IDN?`) got no reply: another network client may hold the scope's SCPI port (it serves
    one at a time), the unit may still be finishing a previous connection's work, or it is not answering (the first exchange waits
    at least 5 s). Not a `NoReply`: nothing here has ever been seen to answer on this connection, so
    the `Scope` follow-up does not apply. The MCP server latches on it as it does on a hang, until `sds_health_check` passes."""


class ScopeNotFound(TransportError):
    """No scope was found: nothing on USB and nothing on the network. The message says what was tried and for how long."""


class LanConnectError(TransportError):
    """The LAN socket could not be opened (the name did not resolve, the connection was refused or timed out). Nothing was sent."""


class IdentityMismatch(TransportError):
    """What was found is not the wanted scope: another model, or not the configured serial."""


class NoReply(TransportError):
    """A query got no answer. This firmware stays silent on queries it does not
    recognise (and logs -113 in its error queue), so every misspelt query costs
    a full timeout. `errors` holds whatever the error queue said afterwards."""

    def __init__(self, message: str, errors: list | None = None):
        super().__init__(message)
        self.errors = errors or []


class NotApplicableNow(NoReply):
    """A query got no reply, the unit logged -200 (execution error), and the unit then answered everything after it: the
    liveness query, the error queue read to its end (only -200 in it) and a second liveness query. That is an observation, not a
    cause: on this unit it has been seen when the query does not exist in the current state (a feature that is off, a mode
    without the field) and once on a unit that was still starting up; it is not the signature of the one hang (the follow-up
    got no reply there). docs/protocol-notes.md, "No reply plus execution error", lists the cases. A subclass of `NoReply`, so
    callers that catch that keep working.
    Nothing is latched: the `Scope` stays usable, and its reply stream is in step unless a late reply arrives after the last check.
    The -200 may not be this query's own: one left in the queue by an earlier command whose confirmation read was lost can make a
    merely slow query look like this case (docs/safety.md). `errors` holds the queue entries (all -200)."""


class BlockError(SdsError):
    """A binary block reply was malformed or truncated."""


class ScopeError(SdsError):
    """The scope answered, but not as expected, or a request was invalid."""


class DecodeResultIncomplete(ScopeError):
    """A decode result over the LAN socket did not end with its sentinel (deadline, over the size cap, the peer closed, the read failed). The
    LAN connection was closed and nothing partial is returned. Deliberately NOT a `TransportError`: the unit may be answering well, so it
    does not count toward the MCP server's "not answering" latch, and the next call simply opens a new connection."""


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
    this unit `:CURSor:MITem?` hung it (display frozen, front panel dead) until
    it was forcibly powered off. A query that got no reply but whose follow-up
    (liveness query and error queue) was answered is `NotApplicableNow`, not this."""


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
            f"stuck, and recovery for this state is {USB_STUCK_RECOVERY} (state (b) is a USB state: over the LAN socket a unit that "
            "stops answering looks like (a), and so does a second network client holding the port, which is released by closing that "
            "client). Ask the owner which one it is. Settings are "
            "kept either way. After recovery run sds_health_check.")

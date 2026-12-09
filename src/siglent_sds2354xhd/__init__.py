"""Driver, CLI and MCP server for the Siglent SDS2354X HD oscilloscope."""

from .errors import (
    BlockError,
    CommandRejected,
    NoReply,
    NotAllowed,
    NotApplicableNow,
    NotConfirmed,
    ScopeError,
    SdsError,
    TransportError,
)

__version__ = "0.1.0"

__all__ = [
    "BlockError",
    "CommandRejected",
    "NoReply",
    "NotAllowed",
    "NotApplicableNow",
    "NotConfirmed",
    "ScopeError",
    "SdsError",
    "TransportError",
    "__version__",
]

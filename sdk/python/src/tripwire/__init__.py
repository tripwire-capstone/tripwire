"""Send an AI agent's traces to Tripwire.

    import tripwire

    tripwire.init()

    @tripwire.trace(input="message")
    def handle_message(message, history, session_id):
        tripwire.set_session(session_id)
        ...

Settings (env): TRIPWIRE_URL, TRIPWIRE_INGEST_KEY, TRIPWIRE_HTTP_PORT (443),
TRIPWIRE_GRPC_PORT (8443).
"""

from ._tracing import (
    NotAllowed,
    flush,
    init,
    record_error,
    set_metadata,
    set_output,
    set_session,
    set_user,
    start_trace,
    step,
    tag,
    tag_trace,
    tool,
    trace,
    trace_id,
)

__all__ = [
    "NotAllowed",
    "flush",
    "init",
    "record_error",
    "set_metadata",
    "set_output",
    "set_session",
    "set_user",
    "start_trace",
    "step",
    "tag",
    "tag_trace",
    "tool",
    "trace",
    "trace_id",
]

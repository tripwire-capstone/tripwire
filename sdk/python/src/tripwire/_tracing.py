"""Tripwire's tracing calls, on top of Laminar's SDK (lmnr).

Nothing from lmnr goes in or out: arguments and return values are plain values, so what runs
underneath can change without the agent's code changing.
"""

import inspect
import logging
import re
from contextlib import contextmanager

from lmnr import Laminar, LaminarClient, observe

from . import _settings

log = logging.getLogger("tripwire")

_settings_in_use = None
_client = None


class NotAllowed(Exception):
    """The project's key isn't allowed to do this (tagging a trace)."""


def init(*, force_http=False):
    """Start tracing. Returns False, and the app runs untraced, without the settings."""
    global _settings_in_use, _client
    try:
        settings = _settings.read()
    except _settings.SettingsError as error:
        log.warning("Tripwire tracing is off: %s", error)
        return False
    if settings is None:
        log.warning("Tripwire tracing is off: set TRIPWIRE_URL and TRIPWIRE_INGEST_KEY")
        return False
    Laminar.initialize(
        project_api_key=settings.ingest_key,
        base_url=settings.url,
        http_port=settings.http_port,
        grpc_port=settings.grpc_port,
        force_http=force_http,
    )
    _settings_in_use, _client = settings, None
    return True


def flush():
    """Send every span still waiting. For scripts and serverless."""
    if _settings_in_use is not None:
        Laminar.flush()


def trace(fn=None, *, input=None, output=None, name=None):
    """One user message and the reply = one trace. Use as @trace or
    @trace(input="message")."""
    return _decorate(fn, name=name, input=input, output=output)


def step(fn=None, *, input=None, output=None, name=None, ignore=None):
    """A step inside the trace (retrieval, reranking, a chained prompt)."""
    return _decorate(fn, name=name, input=input, output=output, ignore=ignore)


def tool(fn=None, *, input=None, output=None, name=None, ignore=None):
    """A tool the model calls."""
    return _decorate(fn, name=name, input=input, output=output, ignore=ignore,
                     span_type="TOOL")


@contextmanager
def start_trace(*, input=None, session=None, user=None, name="trace"):
    """A trace as a block, for code that can't be decorated."""
    with Laminar.start_as_current_span(name=name, input=input, session_id=session,
                                       user_id=user):
        yield


def set_session(session_id):
    Laminar.set_trace_session_id(session_id)


def set_user(user_id):
    Laminar.set_trace_user_id(user_id)


def set_metadata(metadata):
    Laminar.set_trace_metadata(metadata)


def set_output(output):
    Laminar.set_span_output(output)


def tag(*tags):
    Laminar.add_span_tags(list(tags))


def trace_id():
    """The current trace's ID as a string, or None outside a trace."""
    found = Laminar.get_trace_id()
    return None if found is None else str(found)


def record_error(error, tag="error"):
    """Record a caught exception on the current span, and tag it."""
    span = Laminar.get_current_span()
    if span is None:
        return
    span.record_exception(error)
    Laminar.add_span_tags([tag])


def tag_trace(trace_id, *tags):
    """Tag a finished trace, for feedback. Raises NotAllowed on 401/403."""
    global _client
    if _settings_in_use is None:
        log.warning("Tripwire tracing is off: trace %s wasn't tagged", trace_id)
        return
    if _client is None:
        s = _settings_in_use
        _client = LaminarClient(base_url=s.url, project_api_key=s.ingest_key,
                                port=s.http_port)
    try:
        _client.tags.tag(trace_id, list(tags))
    except ValueError as error:
        # lmnr puts the status in the message: "[403] ..."
        if re.search(r"\[(401|403)\]", str(error)):
            raise NotAllowed("this project's key can't tag traces") from error
        raise


def _decorate(fn, *, name, input, output, ignore=None, span_type="DEFAULT"):
    if input is not None and ignore is not None:
        raise TypeError("pass input or ignore, not both")

    def wrap(f):
        options = {"name": name or f.__name__, "span_type": span_type}
        if input is not None:
            options["input_formatter"] = _pick_input(f, input)
        if ignore is not None:
            options["ignore_inputs"] = list(ignore)
        if output == "manual":
            options["ignore_output"] = True
        elif callable(output):
            options["output_formatter"] = output
        elif output is not None:
            raise TypeError('output must be "manual" or a function')
        return observe(**options)(f)

    return wrap if fn is None else wrap(fn)


def _pick_input(fn, input):
    """input as a function of the arguments: as given, or by argument name."""
    if callable(input):
        return input
    signature = inspect.signature(fn)
    if input not in signature.parameters:
        raise TypeError(f"{fn.__qualname__} has no argument named {input!r}")

    def pick(*args, **kwargs):
        bound = signature.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        return bound.arguments.get(input)

    return pick

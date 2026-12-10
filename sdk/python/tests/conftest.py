"""A fake Tripwire: takes OTLP/HTTP spans and trace tags, and keeps them."""

import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

import tripwire

KEY = "test-ingest-key"
NO_TAG_KEY = "ingest-key-that-cant-tag"


class FakeTripwire:
    def __init__(self):
        self.spans = []
        self.tags = []
        self.headers = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.port = self.server.server_address[1]

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                fake.headers.append(dict(self.headers))
                if self.path == "/v1/traces":
                    fake._keep_spans(body)
                    self._reply(200)
                elif self.path == "/v1/tag":
                    allowed = self.headers["Authorization"] == f"Bearer {KEY}"
                    if allowed:
                        fake.tags.append(json.loads(body))
                    self._reply(200 if allowed else 403)
                else:
                    self._reply(404)

            def _reply(self, status):
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        return Handler

    def _keep_spans(self, body):
        request = ExportTraceServiceRequest()
        request.ParseFromString(body)
        for resource in request.resource_spans:
            for scope in resource.scope_spans:
                for span in scope.spans:
                    self.spans.append(span)

    def take(self):
        """Send what's waiting, then return and forget the spans received."""
        tripwire.flush()
        spans, self.spans = self.spans, []
        return {span.name: Span(span) for span in spans}


class Span:
    """The parts of an OTLP span the tests look at."""

    def __init__(self, span):
        self.trace_id = span.trace_id.hex()
        self.attributes = {a.key: _value(a.value) for a in span.attributes}
        self.events = [event.name for event in span.events]

    def json(self, key):
        return json.loads(self.attributes[key])


def _value(value):
    kind = value.WhichOneof("value")
    if kind == "array_value":
        return [_value(v) for v in value.array_value.values]
    return getattr(value, kind)


@pytest.fixture(scope="session")
def fake():
    server = FakeTripwire()
    thread = threading.Thread(target=server.server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.server.shutdown()


@pytest.fixture(scope="session")
def traced(fake):
    """Tracing on, over HTTP to the fake. Laminar can only start once."""
    mp = pytest.MonkeyPatch()
    mp.setenv("TRIPWIRE_URL", "http://127.0.0.1")
    mp.setenv("TRIPWIRE_INGEST_KEY", KEY)
    mp.setenv("TRIPWIRE_HTTP_PORT", str(fake.port))
    assert tripwire.init(force_http=True)
    yield fake
    mp.undo()


@pytest.fixture
def spans(traced):
    traced.take()
    return traced

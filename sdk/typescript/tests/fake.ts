// A fake Tripwire: takes OTLP/HTTP spans and trace tags, and keeps them.

import { createServer, type IncomingMessage, type Server } from "node:http";
import { gunzipSync } from "node:zlib";
import protobuf from "protobufjs";

export const KEY = "test-ingest-key";

// The parts of OTLP's trace proto the tests read
const OTLP = protobuf.parse(`
  syntax = "proto3";
  message Request { repeated ResourceSpans resource_spans = 1; }
  message ResourceSpans { repeated ScopeSpans scope_spans = 2; }
  message ScopeSpans { repeated Span spans = 2; }
  message Span {
    bytes trace_id = 1;
    string name = 5;
    repeated KeyValue attributes = 9;
    repeated Event events = 11;
  }
  message Event { string name = 2; }
  message KeyValue { string key = 1; AnyValue value = 2; }
  message AnyValue {
    oneof value {
      string string_value = 1;
      bool bool_value = 2;
      int64 int_value = 3;
      double double_value = 4;
      ArrayValue array_value = 5;
    }
  }
  message ArrayValue { repeated AnyValue values = 1; }
`).root.lookupType("Request");

export interface Span {
  name: string;
  traceId: string;
  attributes: Record<string, unknown>;
  events: string[];
  json(key: string): unknown;
}

export class FakeTripwire {
  spans: Span[] = [];
  tags: unknown[] = [];
  /** Answer tag requests 403, as for a key that can't tag. */
  refuseTags = false;
  port = 0;
  private server: Server;

  constructor() {
    this.server = createServer(async (req, res) => {
      const body = await read(req);
      if (req.url === "/v1/traces") {
        this.keepSpans(body);
        res.writeHead(200).end();
      } else if (req.url === "/v1/tag") {
        const allowed = !this.refuseTags && req.headers.authorization === `Bearer ${KEY}`;
        if (allowed) this.tags.push(JSON.parse(body.toString()));
        res.writeHead(allowed ? 200 : 403, { "Content-Type": "application/json" });
        res.end(allowed ? "{}" : '{"error":"forbidden"}');
      } else {
        res.writeHead(404).end();
      }
    });
  }

  async start(): Promise<void> {
    await new Promise<void>((done) => this.server.listen(0, "127.0.0.1", done));
    const address = this.server.address();
    if (address && typeof address === "object") this.port = address.port;
  }

  stop(): Promise<void> {
    return new Promise((done) => this.server.close(() => done()));
  }

  /** Spans received so far, by name, then forgotten. Flush first. */
  take(): Record<string, Span> {
    const byName = Object.fromEntries(this.spans.map((s) => [s.name, s]));
    this.spans = [];
    return byName;
  }

  private keepSpans(body: Buffer) {
    const request = OTLP.toObject(OTLP.decode(body), { longs: Number, bytes: Buffer }) as any;
    for (const resource of request.resourceSpans ?? []) {
      for (const scope of resource.scopeSpans ?? []) {
        for (const span of scope.spans ?? []) this.spans.push(toSpan(span));
      }
    }
  }
}

function toSpan(raw: any): Span {
  const attributes = Object.fromEntries(
    (raw.attributes ?? []).map((a: any) => [a.key, value(a.value)]),
  );
  return {
    name: raw.name,
    traceId: Buffer.from(raw.traceId).toString("hex"),
    attributes,
    events: (raw.events ?? []).map((e: any) => e.name),
    json: (key) => JSON.parse(String(attributes[key])),
  };
}

function value(v: any): unknown {
  if (v === undefined || v === null) return undefined;
  if (v.arrayValue) return (v.arrayValue.values ?? []).map(value);
  return v.stringValue ?? v.boolValue ?? v.intValue ?? v.doubleValue;
}

async function read(req: IncomingMessage): Promise<Buffer> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  const body = Buffer.concat(chunks);
  return req.headers["content-encoding"] === "gzip" ? gunzipSync(body) : body;
}

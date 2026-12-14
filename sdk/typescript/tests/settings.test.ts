// Settings, and init() before Laminar starts: no network here.

import { Laminar } from "@lmnr-ai/lmnr";
import { afterEach, describe, expect, it, vi } from "vitest";

import { readSettings, SettingsError } from "../src/settings.js";
import { tripwire } from "../src/index.js";

const BOTH = { TRIPWIRE_URL: "https://tripwire.example.com/", TRIPWIRE_INGEST_KEY: "k" };

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("readSettings", () => {
  it("is null while the URL or the key is missing", () => {
    expect(readSettings({})).toBeNull();
    expect(readSettings({ TRIPWIRE_URL: "https://t.example.com" })).toBeNull();
    expect(readSettings({ TRIPWIRE_INGEST_KEY: "k" })).toBeNull();
  });

  it("defaults the ports to 443 and 8443, and drops a trailing slash", () => {
    expect(readSettings(BOTH)).toEqual({
      url: "https://tripwire.example.com",
      ingestKey: "k",
      httpPort: 443,
      grpcPort: 8443,
    });
  });

  it("takes the ports from their own settings", () => {
    const s = readSettings({ ...BOTH, TRIPWIRE_HTTP_PORT: "8080", TRIPWIRE_GRPC_PORT: "9090" });
    expect([s?.httpPort, s?.grpcPort]).toEqual([8080, 9090]);
  });

  it("refuses a port in the URL", () => {
    expect(() => readSettings({ ...BOTH, TRIPWIRE_URL: "https://t.example.com:8443" })).toThrow(
      /TRIPWIRE_HTTP_PORT or TRIPWIRE_GRPC_PORT/,
    );
  });

  it.each(["abc", "0", "70000", "80.5"])("refuses %j as a port", (port) => {
    expect(() => readSettings({ ...BOTH, TRIPWIRE_HTTP_PORT: port })).toThrow(SettingsError);
  });
});

describe("init", () => {
  it("leaves tracing off without the settings, and the app still runs", async () => {
    vi.stubEnv("TRIPWIRE_URL", "");
    vi.stubEnv("TRIPWIRE_INGEST_KEY", "");
    const started = vi.spyOn(Laminar, "initialize").mockImplementation(() => {});
    const warned = vi.spyOn(console, "warn").mockImplementation(() => {});

    expect(tripwire.init()).toBe(false);
    expect(started).not.toHaveBeenCalled();
    expect(warned.mock.calls[0][0]).toMatch(/set TRIPWIRE_URL and TRIPWIRE_INGEST_KEY/);

    expect(tripwire.trace({ input: "Hello" }, () => "reply")).toBe("reply");
    class Retriever {
      @tripwire.stepMethod()
      retrieve(query: string) {
        tripwire.setOutput(query);
        return [query];
      }
    }
    expect(new Retriever().retrieve("q")).toEqual(["q"]);
    expect(tripwire.traceId()).toBeNull();
    await tripwire.tagTrace("some-trace", "thumbs_down");
    expect(tripwire.aiSdkTelemetry()).toEqual({});
  });

  it("warns, and stays off, on a port in the URL", () => {
    vi.stubEnv("TRIPWIRE_URL", "https://t.example.com:443");
    vi.stubEnv("TRIPWIRE_INGEST_KEY", "k");
    const warned = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(tripwire.init()).toBe(false);
    expect(warned.mock.calls[0][0]).toMatch(/has a port in it/);
  });

  it("stays off on an edge runtime", () => {
    vi.stubEnv("TRIPWIRE_URL", BOTH.TRIPWIRE_URL);
    vi.stubEnv("TRIPWIRE_INGEST_KEY", "k");
    vi.stubGlobal("EdgeRuntime", "edge-runtime");
    vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(tripwire.init()).toBe(false);
  });

  it("sends over gRPC unless asked, and passes both ports", () => {
    vi.stubEnv("TRIPWIRE_URL", BOTH.TRIPWIRE_URL);
    vi.stubEnv("TRIPWIRE_INGEST_KEY", "k");
    const started = vi.spyOn(Laminar, "initialize").mockImplementation(() => {});
    const OpenAI = class {};

    expect(tripwire.init()).toBe(true);
    expect(tripwire.init({ forceHttp: true, instrument: { openai: OpenAI } })).toBe(true);
    expect(started.mock.calls[0][0]).toEqual({
      projectApiKey: "k",
      baseUrl: "https://tripwire.example.com",
      httpPort: 443,
      grpcPort: 8443,
      forceHttp: false,
    });
    expect(started.mock.calls[1][0]).toMatchObject({
      forceHttp: true,
      instrumentModules: { OpenAI },
    });
  });
});

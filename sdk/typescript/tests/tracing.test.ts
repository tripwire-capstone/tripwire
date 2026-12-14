// Real spans from Laminar's SDK, sent over HTTP to a fake Tripwire.

import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { tripwire } from "../src/index.js";
import { toLaminarModules } from "../src/tracing.js";
import { FakeTripwire, KEY } from "./fake.js";

const INPUT = "lmnr.span.input";
const OUTPUT = "lmnr.span.output";
const SESSION = "lmnr.association.properties.session_id";
const USER = "lmnr.association.properties.user_id";
const TAGS = "lmnr.association.properties.tags";

const fake = new FakeTripwire();

async function take() {
  await tripwire.flush();
  return fake.take();
}

beforeAll(async () => {
  await fake.start();
  vi.stubEnv("TRIPWIRE_URL", "http://127.0.0.1");
  vi.stubEnv("TRIPWIRE_INGEST_KEY", KEY);
  vi.stubEnv("TRIPWIRE_HTTP_PORT", String(fake.port));
  // Laminar can only start once per process
  expect(tripwire.init({ forceHttp: true })).toBe(true);
});

beforeEach(async () => {
  await take();
});

afterAll(async () => {
  await tripwire.shutdown();
  await fake.stop();
  vi.unstubAllEnvs();
});

describe("trace", () => {
  it("records the input it's given, the session and the reply", async () => {
    const reply = tripwire.trace(
      { name: "handle_message", input: "Hello", session: "conv-1" },
      () => "Hi there",
    );
    expect(reply).toBe("Hi there");
    const span = (await take())["handle_message"];
    expect(span.json(INPUT)).toBe("Hello");
    expect(span.json(OUTPUT)).toBe("Hi there");
    expect(span.attributes[SESSION]).toBe("conv-1");
  });

  it("is named after the function, else 'trace'", async () => {
    tripwire.trace({}, function handleMessage() {
      return "ok";
    });
    tripwire.trace({}, () => "ok");
    expect(Object.keys(await take()).sort()).toEqual(["handleMessage", "trace"]);
  });

  it("keeps the reply, not the return value, with output: manual", async () => {
    tripwire.trace({ name: "handle_message", input: "Hello", output: "manual" }, () => {
      tripwire.setOutput("The reply");
      return { html: "<p>The reply</p>" };
    });
    expect((await take())["handle_message"].json(OUTPUT)).toBe("The reply");
  });

  it("keeps a message that looks like JSON a string", async () => {
    tripwire.trace({ name: "handle_message", input: "42" }, () => "true");
    const span = (await take())["handle_message"];
    expect(span.json(INPUT)).toBe("42");
    expect(span.json(OUTPUT)).toBe("true");
  });

  it("refuses an output that isn't manual", () => {
    expect(() => tripwire.trace({ output: "auto" as "manual" }, () => 1)).toThrow(TypeError);
  });

  it("works with async functions", async () => {
    const reply = await tripwire.trace({ name: "handle_message", input: "Hello" }, async () => {
      await new Promise((r) => setTimeout(r, 5));
      return "async reply";
    });
    expect(reply).toBe("async reply");
    expect((await take())["handle_message"].json(OUTPUT)).toBe("async reply");
  });

  it("takes user, metadata and tags up front", async () => {
    tripwire.trace(
      { name: "handle_message", user: "u-9", metadata: { route: "faq" }, tags: ["vip"] },
      () => "ok",
    );
    const span = (await take())["handle_message"];
    expect(span.attributes[USER]).toBe("u-9");
    expect(span.attributes["lmnr.association.properties.metadata.route"]).toBe("faq");
    expect(span.attributes[TAGS]).toContain("vip");
  });
});

describe("inside a trace", () => {
  it("puts steps and tools in the same trace", async () => {
    class Pipeline {
      @tripwire.stepMethod({ name: "summarization" })
      async summarize(doc: string) {
        return doc.slice(0, 5);
      }
    }

    await tripwire.trace({ name: "handle_message", input: "Hello" }, async () => {
      const docs = await tripwire.step({ name: "retrieve_docs", input: { query: "Hello" } }, async () => [
        "doc one",
      ]);
      await tripwire.tool({ name: "web_search", input: { query: "Hello" } }, () => "results");
      return new Pipeline().summarize(docs[0]);
    });

    const got = await take();
    expect(got["retrieve_docs"].json(INPUT)).toEqual({ query: "Hello" });
    expect(got["web_search"].attributes["lmnr.span.type"]).toBe("TOOL");
    expect(got["summarization"].json(OUTPUT)).toBe("doc o");
    expect(new Set(Object.values(got).map((s) => s.traceId)).size).toBe(1);
  });

  it("takes a method's input from its arguments", async () => {
    class Retriever {
      @tripwire.stepMethod({ input: (query: string) => query })
      retrieveDocs(query: string, _limit: number) {
        return ["doc"];
      }
    }
    tripwire.trace({ name: "handle_message" }, () => new Retriever().retrieveDocs("refunds", 5));
    const span = (await take())["retrieveDocs"];
    expect(span.json(INPUT)).toBe("refunds");
    expect(span.json(OUTPUT)).toEqual(["doc"]);
  });

  it("works as a legacy (experimentalDecorators) decorator", async () => {
    class Pipeline {
      rerank(docs: string[]) {
        return docs.reverse();
      }
    }
    // What TypeScript emits for @stepMethod() under experimentalDecorators
    const descriptor = Object.getOwnPropertyDescriptor(Pipeline.prototype, "rerank")!;
    tripwire.stepMethod()(Pipeline.prototype, "rerank", descriptor);
    Object.defineProperty(Pipeline.prototype, "rerank", descriptor);

    tripwire.trace({ name: "handle_message" }, () => new Pipeline().rerank(["a", "b"]));
    const got = await take();
    expect(got["rerank"].json(OUTPUT)).toEqual(["b", "a"]);
    expect(got["rerank"].traceId).toBe(got["handle_message"].traceId);
  });

  it("records the user, metadata and tags", async () => {
    tripwire.trace({ name: "handle_message", input: "Hello" }, () => {
      tripwire.setUser("u-1");
      tripwire.setMetadata({ route: "billing", toolIterations: 2 });
      tripwire.tag("off_topic", "refused");
      return "ok";
    });
    const attributes = (await take())["handle_message"].attributes;
    expect(attributes[USER]).toBe("u-1");
    expect(attributes["lmnr.association.properties.metadata.route"]).toBe("billing");
    expect(new Set(attributes[TAGS] as string[])).toEqual(new Set(["off_topic", "refused"]));
  });

  it("sets the session from inside", async () => {
    tripwire.trace({ name: "handle_message" }, () => {
      tripwire.setSession("conv-3");
      return "ok";
    });
    expect((await take())["handle_message"].attributes[SESSION]).toBe("conv-3");
  });

  it("records a handled error and tags it", async () => {
    tripwire.trace({ name: "handle_message", input: "Hello" }, () => {
      try {
        throw new Error("model timed out");
      } catch (error) {
        tripwire.recordError(error);
        tripwire.setOutput("Sorry, try again.");
        return "Sorry, try again.";
      }
    });
    const span = (await take())["handle_message"];
    expect(span.events).toContain("exception");
    expect(span.attributes[TAGS]).toContain("error");
  });
});

describe("trace IDs and feedback", () => {
  it("gives the trace ID inside a trace, and null outside", async () => {
    const found = tripwire.trace({ name: "handle_message" }, () => tripwire.traceId());
    expect(tripwire.traceId()).toBeNull();
    expect(found?.replaceAll("-", "")).toBe((await take())["handle_message"].traceId);
  });

  it("tags a finished trace over HTTP with the key", async () => {
    const found = tripwire.trace({ name: "handle_message" }, () => tripwire.traceId())!;
    await take();
    await tripwire.tagTrace(found, "thumbs_down");
    expect(fake.tags.at(-1)).toEqual({ traceId: found, names: ["thumbs_down"] });
  });

  it("throws NotAllowed when the key can't tag", async () => {
    const found = tripwire.trace({ name: "handle_message" }, () => tripwire.traceId())!;
    fake.refuseTags = true;
    try {
      await expect(tripwire.tagTrace(found, "thumbs_down")).rejects.toThrow(tripwire.NotAllowed);
    } finally {
      fake.refuseTags = false;
    }
  });
});

describe("toLaminarModules", () => {
  it("renames Tripwire's keys to Laminar's", () => {
    const openai = {}, anthropic = {}, cb = {}, agents = {};
    expect(
      toLaminarModules({ openai, anthropic, openaiAgents: agents, langchain: { callbackManager: cb } }),
    ).toEqual({
      OpenAI: openai,
      anthropic,
      openAIAgents: agents,
      langchain: {
        callbackManagerModule: cb,
        singletonsModule: undefined,
        chatModelsModule: undefined,
        llmsModule: undefined,
        langgraphModule: undefined,
      },
    });
  });
});

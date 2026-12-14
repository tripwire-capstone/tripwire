// Tripwire's tracing calls, on top of Laminar's SDK (@lmnr-ai/lmnr).
// Nothing from Laminar goes in or out, so what runs underneath can change.

import {
  Laminar,
  LaminarAiSdkTelemetry,
  LaminarClient,
  getTracer,
  observe,
  observeDecorator,
  observeExperimentalDecorator,
} from "@lmnr-ai/lmnr";

import { readSettings, SettingsError, type Settings } from "./settings.js";

type ObserveOptions = Parameters<typeof observe>[0];
type LaminarModules = NonNullable<Parameters<typeof Laminar.patch>[0]>;

/** The project's key isn't allowed to do this (tagging a trace). */
export class NotAllowed extends Error {
  override name = "NotAllowed";
}

export interface InitOptions {
  /** Send traces over HTTP (TRIPWIRE_HTTP_PORT) instead of gRPC. */
  forceHttp?: boolean;
  /** LLM libraries to trace, for ESM or bundled apps. */
  instrument?: Instrument;
}

/** Libraries Laminar traces, under Tripwire's names. */
export interface Instrument {
  openai?: unknown;
  anthropic?: unknown;
  cohere?: unknown;
  openrouter?: unknown;
  openaiAgents?: unknown;
  claudeAgentSdk?: unknown;
  langchain?: {
    callbackManager?: unknown;
    singletons?: unknown;
    chatModels?: unknown;
    llms?: unknown;
    langgraph?: unknown;
  };
  playwright?: unknown;
  puppeteer?: unknown;
  stagehand?: unknown;
  temporal?: unknown;
  typesafe?: unknown;
  kernel?: unknown;
  opencode?: unknown;
}

export interface TraceOptions {
  /** The span's name. Defaults to the function's name, then "trace". */
  name?: string;
  /** The user's message, as the judge should read it. */
  input?: unknown;
  session?: string;
  user?: string;
  metadata?: Record<string, unknown>;
  tags?: string[];
  /** "manual": don't record the return value; call setOutput instead. */
  output?: "manual";
}

export interface StepOptions {
  name?: string;
  input?: unknown;
  output?: "manual";
}

export interface StepMethodOptions {
  /** Defaults to the method's name. */
  name?: string;
  /** What to record as input, from the method's arguments. */
  input?: (...args: any[]) => unknown;
  output?: "manual";
}

let settingsInUse: Settings | null = null;
let client: LaminarClient | null = null;

const warn = (message: string) => console.warn(`[tripwire] ${message}`);

// Untraced, every call just runs the app's code: Laminar isn't touched
const tracing = () => settingsInUse !== null;

/** Start tracing. False, and the app runs untraced, without settings. */
export function init(options: InitOptions = {}): boolean {
  if (isEdgeRuntime()) {
    warn("tracing is off: edge runtimes aren't supported, trace on Node.js");
    return false;
  }
  let settings: Settings | null;
  try {
    settings = readSettings();
  } catch (error) {
    if (!(error instanceof SettingsError)) throw error;
    warn(`tracing is off: ${error.message}`);
    return false;
  }
  if (settings === null) {
    warn("tracing is off: set TRIPWIRE_URL and TRIPWIRE_INGEST_KEY");
    return false;
  }
  Laminar.initialize(laminarOptions(settings, options));
  settingsInUse = settings;
  client = null;
  return true;
}

/** Send every span still waiting. For serverless, between invocations. */
export async function flush(): Promise<void> {
  if (settingsInUse !== null) await Laminar.flush();
}

/** Flush and stop. For scripts and CLIs, before they exit. */
export async function shutdown(): Promise<void> {
  if (settingsInUse !== null) await Laminar.shutdown();
}

/** Trace libraries imported after init(), such as in a Next.js route. */
export function patch(modules: Instrument): void {
  Laminar.patch(toLaminarModules(modules));
}

/** One user message and the reply = one trace. */
export function trace<T>(options: TraceOptions, fn: () => T): T {
  const observed = {
    ...spanOptions(options, fn, "trace"),
    sessionId: options.session,
    userId: options.user,
    metadata: options.metadata,
    tags: options.tags,
  };
  if (!tracing()) return fn();
  return observe(observed, withOutput(fn, options.output));
}

/** A step inside the trace (retrieval, reranking, a chained prompt). */
export function step<T>(options: StepOptions, fn: () => T): T {
  const observed = spanOptions(options, fn, "step");
  if (!tracing()) return fn();
  return observe(observed, withOutput(fn, options.output));
}

/** A tool the model calls. */
export function tool<T>(options: StepOptions, fn: () => T): T {
  const observed = { ...spanOptions(options, fn, "tool"), spanType: "TOOL" as const };
  if (!tracing()) return fn();
  return observe(observed, withOutput(fn, options.output));
}

/** step() as a method decorator, standard or experimentalDecorators. */
export function stepMethod(options: StepMethodOptions = {}) {
  // (method, context) for standard; (target, key, descriptor) for legacy
  return function (target: any, context: any, descriptor?: PropertyDescriptor): any {
    const legacy = descriptor !== undefined;
    const original = legacy ? descriptor.value : target;
    const method = withOutput(original, options.output);
    const name = options.name ?? String(legacy ? context : context.name);
    const base = spanOptions({ name, output: options.output }, method, "step");
    const config = (_this: unknown, ...args: unknown[]) =>
      options.input ? { ...base, input: asJson(options.input(...args)) } : base;
    let observed: Function;
    if (legacy) {
      descriptor.value = method;
      observeExperimentalDecorator(config)(target, context, descriptor);
      observed = descriptor.value;
    } else {
      observed = observeDecorator(config)(method, context);
    }
    // Decorators run when the class is defined, often before init()
    const dispatch = function (this: unknown, ...args: unknown[]) {
      return (tracing() ? observed : original).apply(this, args);
    };
    if (!legacy) return dispatch;
    descriptor.value = dispatch;
    return descriptor;
  };
}

export function setSession(sessionId: string): void {
  if (tracing()) Laminar.setTraceSessionId(sessionId);
}

export function setUser(userId: string): void {
  if (tracing()) Laminar.setTraceUserId(userId);
}

export function setMetadata(metadata: Record<string, unknown>): void {
  if (tracing()) Laminar.setTraceMetadata(metadata);
}

export function setOutput(output: unknown): void {
  if (tracing()) Laminar.setSpanOutput(asJson(output));
}

export function tag(...tags: string[]): void {
  if (tracing()) Laminar.addSpanTags(tags);
}

/** The current trace's ID, or null outside a trace. */
export function traceId(): string | null {
  return tracing() ? (Laminar.getTraceId() ?? null) : null;
}

/** Record a caught error on the current span, and tag it. */
export function recordError(error: unknown, tagName = "error"): void {
  const span = tracing() ? Laminar.getCurrentSpan() : undefined;
  if (span === undefined) return;
  span.recordException(error instanceof Error ? error : String(error));
  Laminar.addSpanTags([tagName]);
}

/** Tag a finished trace, for feedback. Throws NotAllowed on 401/403. */
export async function tagTrace(id: string, ...tags: string[]): Promise<void> {
  if (settingsInUse === null) {
    warn(`tracing is off: trace ${id} wasn't tagged`);
    return;
  }
  const s = settingsInUse;
  client ??= new LaminarClient({ baseUrl: s.url, port: s.httpPort, projectApiKey: s.ingestKey });
  try {
    await client.tags.tag(id, tags);
  } catch (error) {
    // Laminar puts the status first: "403 ..."
    if (error instanceof Error && /^(401|403)\b/.test(error.message)) {
      throw new NotAllowed("this project's key can't tag traces", { cause: error });
    }
    throw error;
  }
}

/** For the Claude Agent SDK, when it's ESM or imported before init(). */
export function wrapClaudeAgentQuery<T extends Function>(query: T): T {
  return Laminar.wrapClaudeAgentQuery(query);
}

/** Vercel AI SDK v7, for registerTelemetry(). Also runs init(). */
export function aiSdkTelemetry(options: InitOptions = {}): LaminarAiSdkTelemetry {
  if (settingsInUse === null && !init(options)) {
    // Untraced: an object with no hooks, so the AI SDK records nothing
    return {} as LaminarAiSdkTelemetry;
  }
  return new LaminarAiSdkTelemetry();
}

/** Vercel AI SDK v5/v6, for experimental_telemetry's tracer. */
export function tracer(): ReturnType<typeof getTracer> {
  return getTracer();
}

// ---- helpers

function laminarOptions(s: Settings, options: InitOptions) {
  return {
    projectApiKey: s.ingestKey,
    baseUrl: s.url,
    httpPort: s.httpPort,
    grpcPort: s.grpcPort,
    forceHttp: options.forceHttp ?? false,
    ...(options.instrument && { instrumentModules: toLaminarModules(options.instrument) }),
  };
}

/** Tripwire's library names to Laminar's instrumentModules keys. */
export function toLaminarModules(instrument: Instrument): LaminarModules {
  const { openai, openaiAgents, claudeAgentSdk, langchain, ...same } = instrument;
  const modules: Record<string, unknown> = { ...same };
  if (openai !== undefined) modules.OpenAI = openai;
  if (openaiAgents !== undefined) modules.openAIAgents = openaiAgents;
  if (claudeAgentSdk !== undefined) modules.claudeAgentSDK = claudeAgentSdk;
  if (langchain !== undefined) {
    modules.langchain = {
      callbackManagerModule: langchain.callbackManager,
      singletonsModule: langchain.singletons,
      chatModelsModule: langchain.chatModels,
      llmsModule: langchain.llms,
      langgraphModule: langchain.langgraph,
    };
  }
  return modules as LaminarModules;
}

function spanOptions(options: StepOptions, fn: Function, fallback: string): ObserveOptions {
  if (options.output !== undefined && options.output !== "manual") {
    throw new TypeError('output must be "manual" or left out');
  }
  return {
    name: options.name ?? (fn.name || fallback),
    ...(options.input !== undefined && { input: asJson(options.input) }),
    ignoreOutput: true, // withOutput records it
  };
}

// Laminar stores a sync string return raw but an async one as JSON:
// record the output here instead, the same way for both.
function withOutput<F extends Function>(fn: F, output: "manual" | undefined): F {
  if (output === "manual") return fn;
  return function (this: unknown, ...args: unknown[]) {
    const result = fn.apply(this, args);
    if (result instanceof Promise) {
      return result.then((value) => {
        recordOutput(value);
        return value;
      });
    }
    recordOutput(result);
    return result;
  } as unknown as F;
}

// Streams end after the span's function returns: use output "manual"
function recordOutput(value: unknown): void {
  const v = value as { [Symbol.asyncIterator]?: unknown } | null | undefined;
  const isStream =
    typeof v?.[Symbol.asyncIterator] === "function" ||
    (typeof ReadableStream !== "undefined" && value instanceof ReadableStream);
  if (!isStream) setOutput(value);
}

// Laminar stores a plain string as-is, and Tripwire JSON-parses it,
// so "42" would come back a number: encode strings, as lmnr does.
function asJson(value: unknown): unknown {
  return typeof value === "string" ? JSON.stringify(value) : value;
}

function isEdgeRuntime(): boolean {
  const g = globalThis as { EdgeRuntime?: unknown; navigator?: { userAgent?: string } };
  return g.EdgeRuntime !== undefined || g.navigator?.userAgent === "Cloudflare-Workers";
}

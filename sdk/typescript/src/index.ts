// Send an AI agent's traces to Tripwire.
//
//   import { tripwire } from "tripwire-sdk";
//   tripwire.init();
//   await tripwire.trace({ input: message }, () => answer(message));
//
// Env: TRIPWIRE_URL, TRIPWIRE_INGEST_KEY, TRIPWIRE_HTTP_PORT (443),
// TRIPWIRE_GRPC_PORT (8443).

import {
  aiSdkTelemetry,
  flush,
  init,
  NotAllowed,
  patch,
  recordError,
  setMetadata,
  setOutput,
  setSession,
  setUser,
  shutdown,
  step,
  stepMethod,
  tag,
  tagTrace,
  tool,
  trace,
  traceId,
  tracer,
  wrapClaudeAgentQuery,
} from "./tracing.js";

export const tripwire = {
  aiSdkTelemetry,
  flush,
  init,
  NotAllowed,
  patch,
  recordError,
  setMetadata,
  setOutput,
  setSession,
  setUser,
  shutdown,
  step,
  stepMethod,
  tag,
  tagTrace,
  tool,
  trace,
  traceId,
  tracer,
  wrapClaudeAgentQuery,
};

export default tripwire;

export {
  aiSdkTelemetry,
  flush,
  init,
  NotAllowed,
  patch,
  recordError,
  setMetadata,
  setOutput,
  setSession,
  setUser,
  shutdown,
  step,
  stepMethod,
  tag,
  tagTrace,
  tool,
  trace,
  traceId,
  tracer,
  wrapClaudeAgentQuery,
};

export type {
  InitOptions,
  Instrument,
  StepMethodOptions,
  StepOptions,
  TraceOptions,
} from "./tracing.js";

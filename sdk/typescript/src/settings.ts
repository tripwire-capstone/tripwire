// Tripwire's settings, read from the environment.

export const DEFAULT_HTTP_PORT = 443;
export const DEFAULT_GRPC_PORT = 8443;

export interface Settings {
  url: string;
  ingestKey: string;
  httpPort: number;
  grpcPort: number;
}

/** A setting is there but can't be used. */
export class SettingsError extends Error {
  override name = "SettingsError";
}

type Env = Record<string, string | undefined>;

/** The settings, or null while the URL or the key is missing. */
export function readSettings(env: Env = process.env): Settings | null {
  const url = (env.TRIPWIRE_URL ?? "").trim().replace(/\/+$/, "");
  const ingestKey = (env.TRIPWIRE_INGEST_KEY ?? "").trim();
  if (!url || !ingestKey) return null;
  if (/:\d+$/.test(url)) {
    throw new SettingsError(
      "TRIPWIRE_URL has a port in it: put it in TRIPWIRE_HTTP_PORT or TRIPWIRE_GRPC_PORT",
    );
  }
  return {
    url,
    ingestKey,
    httpPort: port(env, "TRIPWIRE_HTTP_PORT", DEFAULT_HTTP_PORT),
    grpcPort: port(env, "TRIPWIRE_GRPC_PORT", DEFAULT_GRPC_PORT),
  };
}

function port(env: Env, name: string, fallback: number): number {
  const value = (env[name] ?? "").trim();
  if (!value) return fallback;
  const n = Number(value);
  if (!/^\d+$/.test(value) || n < 1 || n > 65535) {
    throw new SettingsError(`${name} isn't a port: ${JSON.stringify(value)}`);
  }
  return n;
}

import { Resolver } from "node:dns/promises";
import { setTimeout as sleep } from "node:timers/promises";
import type { DnsProvider } from "../types/config.js";
import type { AddressCheck, DelegationWaitOptions, PublicRecords } from "../types/aws.js";

function normalize(names: string[]): string[] {
  return names.map((n) => n.toLowerCase().replace(/\.$/, "")).sort();
}

export function sameNameServers(a: string[], b: string[]): boolean {
  return a.length > 0 && normalize(a).join() === normalize(b).join();
}

function publicResolver(): Resolver {
  const resolver = new Resolver();
  resolver.setServers(["1.1.1.1", "8.8.8.8"]);
  return resolver;
}

// The domain's NS records as public DNS sees them
export async function publicNameServers(domain: string): Promise<string[]> {
  try {
    return await publicResolver().resolveNs(domain);
  } catch {
    return [];
  }
}

// Record types that would clash with the NS records deploy asks for
const CLASHING_TYPES = ["A", "AAAA", "CNAME"] as const;

// What public DNS already has at the address: its NS records and any A, AAAA or CNAME
export async function publicRecords(hostname: string): Promise<PublicRecords> {
  const resolver = publicResolver();
  const has = async (type: (typeof CLASHING_TYPES)[number]): Promise<boolean> => {
    try {
      return (await resolver.resolve(hostname, type)).length > 0;
    } catch {
      return false;
    }
  };
  const [nameServers, ...found] = await Promise.all([
    publicNameServers(hostname),
    ...CLASHING_TYPES.map((type) => has(type)),
  ]);
  return { nameServers, clashing: CLASHING_TYPES.filter((type, index) => found[index]) };
}

// Whether the address can be handed to a new Route 53 zone. ownNameServers: the name servers of a zone
// Tripwire already created for it (a deploy stopped during the DNS wait), or null
export function checkAddress(records: PublicRecords, ownNameServers: string[] | null): AddressCheck {
  // A CNAME can't sit next to NS records, so NS records seen through one belong to the name it points at
  if (records.clashing.includes("CNAME")) return { kind: "inUse", types: records.clashing };
  if (records.nameServers.length > 0) {
    if (ownNameServers && sameNameServers(records.nameServers, ownNameServers)) return { kind: "ok" };
    return { kind: "zone", nameServers: normalize(records.nameServers) };
  }
  if (records.clashing.length > 0) return { kind: "inUse", types: records.clashing };
  return { kind: "ok" };
}

// Why an address that's already a DNS zone can't be used, and what to do instead
export function zoneProblem(hostname: string, nameServers: string[]): string {
  return (
    `${hostname} is already its own DNS zone (name servers ${nameServers.join(", ")}).\n` +
    `Use a subdomain such as tripwire.${hostname}. If these are left from an earlier Tripwire ` +
    "deployment, delete them at your DNS provider."
  );
}

// How to add the NS records, in the provider's words when Tripwire knows them
export function delegationNote(domain: string, nameServers: string[], provider?: DnsProvider): string {
  const steps =
    provider === "cloudflare"
      ? "In Cloudflare, open your domain, then DNS → Records → Add record, once per name server:\n" +
        `Type NS, Name ${domain}, Nameserver:`
      : `At your DNS provider, add NS records for ${domain}:`;
  return (
    `${steps}\n\n${nameServers.join("\n")}\n\n` +
    "This usually takes a few minutes. It can take 30 minutes or more if public DNS\n" +
    "remembered an earlier lookup."
  );
}

// Long enough for any provider; after it, deploy stops and a rerun picks up the wait
export const DELEGATION_LIMIT_MS = 60 * 60 * 1000;
const DELEGATION_POLL_MS = 30_000;

// Waits until public DNS sends the domain to the zone. false if it still doesn't after limitMs.
// lookup, pause and now are only replaced in tests.
export async function waitUntilDelegated(
  domain: string,
  expected: string[],
  {
    limitMs = DELEGATION_LIMIT_MS,
    lookup = publicNameServers,
    pause = (ms: number) => sleep(ms),
    now = Date.now,
  }: DelegationWaitOptions = {},
): Promise<boolean> {
  const startedAt = now();
  while (!sameNameServers(await lookup(domain), expected)) {
    if (now() - startedAt >= limitMs) return false;
    await pause(DELEGATION_POLL_MS);
  }
  return true;
}

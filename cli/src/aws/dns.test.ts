import { test } from "node:test";
import assert from "node:assert/strict";
import { checkAddress, delegationNote, sameNameServers, waitUntilDelegated, zoneProblem } from "./dns.js";

const AWS_SERVERS = ["ns-1.awsdns-01.org", "ns-2.awsdns-02.com", "ns-3.awsdns-03.net", "ns-4.awsdns-04.co.uk"];
const CLOUDFLARE_SERVERS = ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"];

test("sameNameServers ignores case, order and trailing dots, but not an empty list", () => {
  assert.equal(sameNameServers(["NS-2.awsdns-02.com.", "ns-1.awsdns-01.org"], ["ns-1.awsdns-01.org", "ns-2.awsdns-02.com"]), true);
  assert.equal(sameNameServers([], []), false);
});

test("checkAddress accepts an address public DNS has nothing for", () => {
  assert.deepEqual(checkAddress({ nameServers: [], clashing: [] }, null), { kind: "ok" });
});

test("checkAddress stops an address that's already its own zone, like a whole domain at Cloudflare", () => {
  assert.deepEqual(checkAddress({ nameServers: CLOUDFLARE_SERVERS, clashing: ["A"] }, null), {
    kind: "zone",
    nameServers: CLOUDFLARE_SERVERS,
  });
});

test("checkAddress accepts NS records that point at the zone Tripwire already created", () => {
  assert.deepEqual(checkAddress({ nameServers: [...AWS_SERVERS].reverse(), clashing: [] }, AWS_SERVERS), { kind: "ok" });
});

test("checkAddress stops NS records left from an older Tripwire zone", () => {
  const leftover = ["ns-9.awsdns-09.org", "ns-8.awsdns-08.com"];
  assert.equal(checkAddress({ nameServers: leftover, clashing: [] }, AWS_SERVERS).kind, "zone");
  assert.equal(checkAddress({ nameServers: leftover, clashing: [] }, null).kind, "zone");
});

test("checkAddress reports an address that already points somewhere", () => {
  assert.deepEqual(checkAddress({ nameServers: [], clashing: ["A", "AAAA"] }, null), {
    kind: "inUse",
    types: ["A", "AAAA"],
  });
});

test("checkAddress treats a CNAME as in use, not as a zone, though public DNS shows its target's NS records", () => {
  // www.github.com: a CNAME to github.com, whose name servers come back for an NS lookup
  assert.deepEqual(checkAddress({ nameServers: AWS_SERVERS, clashing: ["A", "CNAME"] }, null), {
    kind: "inUse",
    types: ["A", "CNAME"],
  });
});

test("zoneProblem suggests a subdomain and mentions leftover records", () => {
  const message = zoneProblem("example.com", CLOUDFLARE_SERVERS);
  assert.match(message, /example\.com is already its own DNS zone/);
  assert.match(message, /ada\.ns\.cloudflare\.com, bob\.ns\.cloudflare\.com/);
  assert.match(message, /tripwire\.example\.com/);
  assert.match(message, /left from an earlier Tripwire deployment/);
});

test("delegationNote gives Cloudflare users Cloudflare's steps", () => {
  const note = delegationNote("laminar.example.com", AWS_SERVERS, "cloudflare");
  assert.match(note, /In Cloudflare/);
  // Cloudflare's NS form labels the value field "Nameserver"
  assert.match(note, /Type NS, Name laminar\.example\.com, Nameserver:/);
  for (const server of AWS_SERVERS) assert.match(note, new RegExp(server.replace(/\./g, "\\.")));
  assert.match(note, /30 minutes or more/);
});

test("delegationNote gives other providers, and configs saved before the choice, the generic steps", () => {
  for (const provider of ["other", undefined] as const) {
    const note = delegationNote("laminar.example.com", AWS_SERVERS, provider);
    assert.match(note, /At your DNS provider, add NS records for laminar\.example\.com/);
    assert.doesNotMatch(note, /Cloudflare/);
    assert.match(note, /30 minutes or more/);
  }
});

test("waitUntilDelegated returns once public DNS shows the zone's name servers", async () => {
  const answers = [[], CLOUDFLARE_SERVERS, AWS_SERVERS];
  let clock = 0;
  const delegated = await waitUntilDelegated("laminar.example.com", AWS_SERVERS, {
    lookup: async () => answers.shift() ?? [],
    pause: async (ms) => {
      clock += ms;
    },
    now: () => clock,
  });
  assert.equal(delegated, true);
  assert.equal(clock, 60_000);
});

test("waitUntilDelegated gives up after the limit", async () => {
  let clock = 0;
  let lookups = 0;
  const delegated = await waitUntilDelegated("laminar.example.com", AWS_SERVERS, {
    limitMs: 5 * 60_000,
    lookup: async () => {
      lookups += 1;
      return [];
    },
    pause: async (ms) => {
      clock += ms;
    },
    now: () => clock,
  });
  assert.equal(delegated, false);
  assert.equal(clock, 5 * 60_000);
  assert.equal(lookups, 11);
});

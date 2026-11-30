// Where the domain's DNS is hosted (tripwire init asks)
export type DnsProvider = "route53" | "cloudflare" | "other";

// Contents of tripwire.json
export interface TripwireConfig {
  accountId: string;
  region: string;
  domain: string;
  zoneId: string | null;
  // Missing in configs saved before it was added; deploy then shows the generic DNS steps
  dnsProvider?: DnsProvider;
  alertEmail: string;
  laminarUsers: string[];
  freePlan: boolean;
  lastDeploy?: {
    mode: string;
    cliVersion: string;
    at: string;
  };
  lastDestroy?: {
    at: string;
  };
  // The Signals backend (infra/stack/tripwire.tf); missing before the first Tripwire deploy
  tripwire?: TripwireSettings;
}

// No keys or key hints: keys are added in Tripwire → Settings and stored in its database, and the
// Laminar project comes from the key saved there
export interface TripwireSettings {
  // The image the five services run now; empty until the first migration succeeds
  servicesImage?: string;
}

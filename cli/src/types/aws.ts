
export interface Zone {
  id: string;
  name: string;
}

export interface Tag {
  Key: string;
  Value: string;
}

export interface CallerIdentity {
  accountId: string;
  arn: string;
}

export interface IdentityDescription {
  text: string;
  isRoot: boolean;
}

// What public DNS has at an address before Tripwire hands it to a Route 53 zone
export interface PublicRecords {
  nameServers: string[];
  // A, AAAA or CNAME, which can't sit next to NS records at the same name
  clashing: string[];
}

// ok: free to use; zone: already its own DNS zone elsewhere; inUse: points somewhere already
export type AddressCheck =
  | { kind: "ok" }
  | { kind: "zone"; nameServers: string[] }
  | { kind: "inUse"; types: string[] };

// Replaced only in tests, so the wait runs without the network or real time
export interface DelegationWaitOptions {
  limitMs?: number;
  lookup?: (domain: string) => Promise<string[]>;
  pause?: (ms: number) => Promise<unknown>;
  now?: () => number;
}

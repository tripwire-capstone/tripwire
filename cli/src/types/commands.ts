import type { LiveApplyOptions } from "./progress.js";
import type { Restore } from "./terraform.js";
import type { DnsProvider } from "./config.js";

export interface DeployOptions {
  lite?: boolean;
  fresh?: boolean;
  yes?: boolean;
}

export interface StepLabels {
  // Shown while planning and applying, and with its time when done
  title: string;
  // Shown when nothing changes; null removes the line
  unchanged: string | null;
  // Show the apply's groups live instead of a single spinner
  live?: Omit<LiveApplyOptions, "title" | "hint">;
}

export interface DataPlan {
  stackEmpty: boolean;
  restore?: Restore;
  summary: string;
  // The image Tripwire's services run now, from the stack's state; undefined = no services
  servicesImage?: string;
}

export interface DestroyOptions {
  yes?: boolean;
}

export interface DomainChoice {
  domain: string;
  zoneId: string | null;
  dnsProvider: DnsProvider;
}

export interface RemoveOptions {
  yes?: boolean;
}

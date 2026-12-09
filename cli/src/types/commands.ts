import type { LiveApplyOptions } from "./progress.js";
import type { DnsProvider } from "./config.js";

export interface DeployOptions {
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
  summary: string;
  // The image Tripwire's services run now, from the stack's state; undefined = no services
  servicesImage?: string;
}

export interface DestroyOptions {
  yes?: boolean;
}

// One project folder's removal in `tripwire destroy`
export interface RemoveLabels {
  title: string;
  estimate?: string;
  usualSeconds: number;
}

export interface DomainChoice {
  domain: string;
  zoneId: string | null;
  dnsProvider: DnsProvider;
}

export interface RemoveOptions {
  yes?: boolean;
}

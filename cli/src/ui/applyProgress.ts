import { applyEvent, finishProgress, startProgress } from "./progressGroups.js";
import { progressBlock, showProgress } from "./progressView.js";
import { CommandError, type Log } from "../core/run.js";
import { tfApply } from "../terraform/terraform.js";
import type { Block, LiveApplyOptions } from "../types/progress.js";
import type { Plan, StackName } from "../types/terraform.js";

// Puts hint before the "Full log:" line of an error message, or at the end
export function withHint(message: string, hint: string): string {
  const marker = "\n\nFull log:";
  const at = message.lastIndexOf(marker);
  return at === -1 ? `${message}\n\n${hint}` : `${message.slice(0, at)}\n\n${hint}${message.slice(at + 1)}`;
}

// ACM refused the certificate because the domain's CAA records don't list Amazon
export const CAA_HINT =
  "Your domain has CAA records, which list who may issue HTTPS certificates for it, and Amazon\n" +
  "isn't on the list. At your DNS provider, add a CAA record `0 issue \"amazon.com\"` next to the\n" +
  "existing ones (on the same name).";

// The hint for a failed command, with the CAA explanation first when that's why it failed
export function hintFor(err: CommandError, hint: string): string {
  return `${err.message}\n${err.stderr}`.includes("CAA_ERROR") ? `${CAA_HINT}\n\n${hint}` : hint;
}

// Applies the saved plan while showing its groups live
export async function applyWithProgress(
  log: Log,
  stack: StackName,
  plan: Plan,
  options: LiveApplyOptions,
): Promise<void> {
  const progress = startProgress(plan, options.action, Date.now(), options.stack);
  let status: Block["status"] = "running";
  const display = showProgress(() =>
    progressBlock(progress, {
      title: options.title,
      estimate: options.estimate,
      usualSeconds: options.usualSeconds,
      now: Date.now(),
      status,
    }),
  );

  try {
    await tfApply(log, stack, (event) => applyEvent(progress, event, Date.now()));
    finishProgress(progress, Date.now());
    status = "done";
  } catch (err) {
    status = "failed";
    if (err instanceof CommandError) throw new CommandError(withHint(err.message, hintFor(err, options.hint)), err.stderr);
    throw err;
  } finally {
    display.stop();
  }
}

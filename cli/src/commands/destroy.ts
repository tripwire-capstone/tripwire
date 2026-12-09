import { rm, rmdir } from "node:fs/promises";
import * as p from "@clack/prompts";
import { checkLogin } from "../aws/checks.js";
import { readConfig } from "../core/config.js";
import { UserError } from "../core/errors.js";
import { syncInfra } from "../terraform/infra.js";
import { bucketExists } from "../terraform/bootstrap.js";
import { pluginCacheDir } from "../terraform/pluginCache.js";
import { bundledInfraDir, deploymentDir, tripwireHome } from "../core/paths.js";
import { Log } from "../core/run.js";
import { deleteSnapshots, listSnapshots, snapshotCount } from "../aws/snapshots.js";
import { applyWithProgress } from "../ui/applyProgress.js";
import {
  discardPlan,
  hasResources,
  tfApply,
  tfInit,
  tfPlan,
  tfPlanJson,
  writeSettings,
} from "../terraform/terraform.js";
import { stateBucketName } from "../terraform/tfvars.js";
import { answer, downloadingNote, step } from "../ui/ui.js";
import type { DestroyOptions, RemoveLabels } from "../types/commands.js";
import type { TripwireConfig } from "../types/config.js";
import type { Plan, StackName } from "../types/terraform.js";

const HINT = "Run `tripwire destroy` again to continue where it stopped.";

// Destroys one project folder with live progress; shows nothing if it holds nothing.
// before runs once there's something to destroy, ahead of the destroy plan.
async function removeProject(
  log: Log,
  stack: StackName,
  labels: RemoveLabels,
  before?: () => Promise<void>,
): Promise<void> {
  const spin = p.spinner({ indicator: "timer" });
  spin.start(labels.title);
  let plan: Plan | undefined;
  try {
    await tfInit(log, stack, () => spin.message(downloadingNote(labels.title)));
    spin.message(labels.title);
    if (await hasResources(log, stack)) {
      if (before) await before();
      if (await tfPlan(log, stack, ["-destroy"])) plan = await tfPlanJson(log, stack);
    }
  } catch (err) {
    spin.error(labels.title);
    throw err;
  }
  spin.clear();
  if (!plan) {
    await discardPlan(stack);
    return;
  }
  await applyWithProgress(log, stack, plan, { ...labels, action: "remove", stack, hint: HINT });
}

// Terraform empties the bucket on destroy only once force_destroy is in its state, and
// deployments made before force_destroy was added don't have it yet
async function recordForceDestroy(log: Log): Promise<void> {
  if (await tfPlan(log, "bootstrap", ["-target=aws_s3_bucket.state"])) {
    await tfApply(log, "bootstrap");
  } else {
    await discardPlan("bootstrap");
  }
}

// ~/.tripwire's deployment folder (settings, Terraform code, logs) and plugin cache; ~/.tripwire
// itself only if nothing else is in it, since TRIPWIRE_HOME can point at a folder the user owns
async function removeLocalFiles(): Promise<void> {
  await rm(deploymentDir(), { recursive: true, force: true });
  await rm(pluginCacheDir(), { recursive: true, force: true });
  try {
    await rmdir(tripwireHome());
  } catch {
    // Not empty, or already gone: either way there's nothing of ours left in it
  }
}

const warning = (config: TripwireConfig): string =>
  [
    "This permanently deletes Tripwire from your AWS account:",
    "  Laminar and Tripwire, with every trace, signal, cluster and saved key",
    "  the database, the data box, the load balancer and the logins",
    config.zoneId
      ? `  the HTTPS certificate and Tripwire's records in your ${config.domain} zone`
      : `  the DNS zone for ${config.domain} and the HTTPS certificate`,
    "  every backup snapshot",
    "  the bucket that holds Terraform's records of the deployment",
    "and the Tripwire settings on this computer. It can't be undone.",
  ].join("\n");

export async function destroy(options: DestroyOptions): Promise<void> {
  p.intro("tripwire destroy");
  const config = await readConfig();
  if (!config) throw new UserError("Nothing to destroy: there are no Tripwire settings on this computer.");

  const log = new Log("destroy");
  await step(
    "Checking Terraform and your AWS login",
    () => checkLogin(log, config),
    () => `AWS account ${config.accountId}`,
  );

  await syncInfra(bundledInfraDir(), deploymentDir());
  await writeSettings(config);

  p.log.warn(warning(config));
  if (!options.yes) {
    answer(
      await p.text({
        message: 'Type "delete" to proceed',
        validate: (value) => (value === "delete" ? undefined : 'Type "delete", or Ctrl-C to cancel'),
      }),
    );
  }

  // The stack's and persistent's state files live in the bucket: without it, neither holds anything
  const hasBucket = await bucketExists(log, stateBucketName(config.accountId, config.region));

  if (hasBucket) {
    // No final snapshots, so mostly the database (~5 min) and the load balancer; not yet timed
    await removeProject(log, "stack", {
      title: "Removing Tripwire and Laminar",
      estimate: "usually 5–10 minutes",
      usualSeconds: 15 * 60,
    });
    await removeProject(log, "persistent", {
      title: "Removing the domain setup and secrets",
      estimate: "usually under a minute",
      usualSeconds: 5 * 60,
    });
  }

  // Made by AWS, not Terraform, so the destroys above leave them; after the stack is gone, so
  // the snapshot schedule can't add one meanwhile
  await step(
    "Deleting backup snapshots",
    async () => {
      const snapshots = await listSnapshots(log, config.region);
      await deleteSnapshots(log, config.region, snapshots);
      return snapshotCount(snapshots);
    },
    (count) => (count === 0 ? "No backup snapshots left" : `Deleted ${count} backup snapshots`),
  );

  if (hasBucket) {
    await removeProject(
      log,
      "bootstrap",
      { title: "Removing the state bucket", estimate: "usually under a minute", usualSeconds: 5 * 60 },
      () => recordForceDestroy(log),
    );
  }

  // Last: the log file is in here
  await removeLocalFiles();

  const notes = ["Nothing of Tripwire is left in your AWS account or on this computer."];
  if (!config.zoneId) {
    notes.push(`You can now delete the 4 NS records for ${config.domain} at your DNS provider.`);
  }
  p.note(notes.join("\n"), "Removed");
  p.outro("Run `tripwire init` to set Tripwire up again.");
}

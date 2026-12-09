import { DEPLOYMENT_NAME } from "../core/paths.js";
import { CommandError, run, type Log } from "../core/run.js";
import type { Snapshots } from "../types/snapshots.js";

export function snapshotCount(snapshots: Snapshots): number {
  return snapshots.db.length + snapshots.volumes.length;
}

// Snapshots AWS is still making, which can't be deleted until they finish
export function stillCreating(snapshots: Snapshots): Snapshots {
  return {
    db: snapshots.db.filter((s) => s.status !== "available"),
    volumes: snapshots.volumes.filter((s) => s.state !== "completed"),
  };
}

// Every Tripwire snapshot left in the account: the data volume's scheduled snapshots, and final
// snapshots of the database and data volume that destroys before this version took
export async function listSnapshots(log: Log, region: string): Promise<Snapshots> {
  const dbOut = await run(log, "aws", [
    "rds", "describe-db-snapshots", "--snapshot-type", "manual", "--region", region,
    "--query",
    `DBSnapshots[?starts_with(DBSnapshotIdentifier, '${DEPLOYMENT_NAME}-db-final-')]` +
      ".{id: DBSnapshotIdentifier, status: Status}",
    "--output", "json",
  ]);
  const volumeOut = await run(log, "aws", [
    "ec2", "describe-snapshots", "--owner-ids", "self", "--region", region,
    "--filters",
    `Name=tag:Project,Values=${DEPLOYMENT_NAME}`,
    `Name=tag:Backup,Values=${DEPLOYMENT_NAME}-data`,
    "--query", "Snapshots[].{id: SnapshotId, state: State}",
    "--output", "json",
  ]);
  return {
    db: JSON.parse(dbOut) as Snapshots["db"],
    volumes: JSON.parse(volumeOut) as Snapshots["volumes"],
  };
}

// aws wait gives up after a set time; keep going unless it really failed
async function waitLonger(log: Log, args: string[]): Promise<void> {
  for (let attempt = 1; ; attempt++) {
    try {
      await run(log, "aws", args);
      return;
    } catch (err) {
      const timedOut = err instanceof CommandError && err.message.includes("Max attempts exceeded");
      if (!timedOut || attempt === 3) throw err;
    }
  }
}

// Deletes the snapshots, first waiting for any AWS is still making
export async function deleteSnapshots(log: Log, region: string, snapshots: Snapshots): Promise<void> {
  const creating = stillCreating(snapshots);
  for (const { id } of creating.db) {
    await waitLonger(log, ["rds", "wait", "db-snapshot-available", "--db-snapshot-identifier", id, "--region", region]);
  }
  for (const { id } of creating.volumes) {
    await waitLonger(log, ["ec2", "wait", "snapshot-completed", "--snapshot-ids", id, "--region", region]);
  }

  for (const { id } of snapshots.db) {
    await run(log, "aws", ["rds", "delete-db-snapshot", "--db-snapshot-identifier", id, "--region", region]);
  }
  for (const { id } of snapshots.volumes) {
    await run(log, "aws", ["ec2", "delete-snapshot", "--snapshot-id", id, "--region", region]);
  }
}

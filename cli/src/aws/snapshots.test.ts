import { test } from "node:test";
import assert from "node:assert/strict";
import { snapshotCount, stillCreating } from "./snapshots.js";
import type { Snapshots } from "../types/snapshots.js";

const snapshots: Snapshots = {
  db: [
    { id: "tripwire-db-final-aaa", status: "available" },
    { id: "tripwire-db-final-bbb", status: "creating" },
  ],
  volumes: [
    { id: "snap-done", state: "completed" },
    { id: "snap-pending", state: "pending" },
  ],
};

test("snapshotCount counts database and volume snapshots", () => {
  assert.equal(snapshotCount(snapshots), 4);
  assert.equal(snapshotCount({ db: [], volumes: [] }), 0);
});

test("stillCreating keeps only the snapshots AWS hasn't finished", () => {
  assert.deepEqual(stillCreating(snapshots), {
    db: [{ id: "tripwire-db-final-bbb", status: "creating" }],
    volumes: [{ id: "snap-pending", state: "pending" }],
  });
});

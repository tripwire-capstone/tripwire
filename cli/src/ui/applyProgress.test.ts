import { test } from "node:test";
import assert from "node:assert/strict";
import { CommandError } from "../core/run.js";
import { CAA_HINT, hintFor, withHint } from "./applyProgress.js";

test("withHint puts the hint before the log path", () => {
  assert.equal(
    withHint("creating EC2 Instance\nInsufficientInstanceCapacity\n\nFull log: /tmp/deploy.log", "Run it again."),
    "creating EC2 Instance\nInsufficientInstanceCapacity\n\nRun it again.\nFull log: /tmp/deploy.log",
  );
});

test("withHint adds the hint at the end when there's no log path", () => {
  assert.equal(withHint("Something failed", "Run it again."), "Something failed\n\nRun it again.");
});

test("hintFor puts the CAA explanation first when ACM refused the certificate over CAA", () => {
  const err = new CommandError(
    "waiting for ACM Certificate (arn) to be issued: unexpected state 'FAILED', wanted target 'ISSUED'. last error: CAA_ERROR",
  );
  assert.equal(hintFor(err, "Run it again."), `${CAA_HINT}\n\nRun it again.`);
});

test("hintFor finds CAA_ERROR in the program's stderr too", () => {
  const err = new CommandError("terraform failed", "Error: last error: CAA_ERROR");
  assert.equal(hintFor(err, "Run it again."), `${CAA_HINT}\n\nRun it again.`);
});

test("hintFor keeps just the usual hint for other failures", () => {
  assert.equal(hintFor(new CommandError("InsufficientInstanceCapacity", ""), "Run it again."), "Run it again.");
});

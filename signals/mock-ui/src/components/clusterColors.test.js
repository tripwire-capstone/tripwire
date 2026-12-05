// Tests for which clusters get colors (clusterColors.ts): `npm test`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { clusterColorSlots } from './clusterColors.ts';

const c = (id, count) => ({ id, count });
const slots = (clusters, n = 3) => Object.fromEntries(clusterColorSlots(clusters, n));

test('the biggest clusters in the window get colors, in creation order', () => {
  // Sizes say 30 > 20 > 10 > 5; creation order (id) decides the colors among the top 3.
  assert.deepEqual(slots([c(7, 30), c(2, 20), c(9, 10), c(4, 5)]), { 2: 0, 7: 1, 9: 2 });
});

test('two colored clusters trading places in size keep their colors', () => {
  const before = slots([c(1, 50), c(2, 40), c(3, 30), c(4, 1)]);
  const after = slots([c(1, 40), c(2, 50), c(3, 30), c(4, 1)]);
  assert.deepEqual(after, before);
});

test('a cluster leaving the window gives its color to the next biggest', () => {
  // Cluster 1 was a big incident; once its events are older than the window it isn't in the list at all.
  assert.deepEqual(slots([c(2, 40), c(3, 30), c(4, 20), c(5, 10)]), { 2: 0, 3: 1, 4: 2 });
});

test('fewer clusters than colors: every cluster gets one', () => {
  assert.deepEqual(slots([c(5, 3), c(8, 9)]), { 5: 0, 8: 1 });
});

test('no clusters: no colors', () => {
  assert.equal(clusterColorSlots([], 8).size, 0);
});

test('equal sizes at the cut: the older cluster gets the color', () => {
  assert.deepEqual(slots([c(1, 10), c(2, 10), c(3, 10), c(4, 10)]), { 1: 0, 2: 1, 3: 2 });
});

test("doesn't reorder the caller's list", () => {
  const list = [c(3, 1), c(1, 9)];
  clusterColorSlots(list, 8);
  assert.deepEqual(list, [c(3, 1), c(1, 9)]);
});

// Tests for bar sizes (timeRange.js): `npm test`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PRESETS, bucketMinutesFor, makeBuckets, addHours } from './timeRange.js';

const bars = (hours) => (hours * 60) / bucketMinutesFor(hours);

test('every preset range shows about 25-50 bars', () => {
  for (const p of PRESETS) {
    const n = bars(p.hours);
    assert.ok(n >= 25 && n <= 50, `${p.label}: ${n} bars`);
  }
});

test('custom ranges stay readable: never more than 50 bars, never fewer than 12', () => {
  for (const hours of [0.5, 1, 1.5, 2, 4, 6, 7, 12, 25, 48, 96, 168, 200, 744, 745, 2232, 2233, 8760]) {
    const n = bars(hours);
    assert.ok(n <= 50 && n >= 12, `${hours} h: ${n} bars`);
  }
});

test('a 2-hour range gets 5-minute bars (24 bars)', () => {
  assert.equal(bucketMinutesFor(2), 5);
});

test('every bar size divides a day or is whole days, so bars line up with the API', () => {
  for (const hours of [1, 3, 6, 24, 72, 168, 720, 2160, 4320]) {
    const m = bucketMinutesFor(hours);
    assert.ok(1440 % m === 0 || m % 1440 === 0, `${m} minutes`);
  }
});

test('4-hour bars start on local midnight, 4 AM, 8 AM, …', () => {
  const end = '2026-12-05T21:00:00';
  for (const b of makeBuckets(addHours(end, -168), end, 240)) {
    const local = new Date(`${b.start}Z`);
    assert.equal(local.getHours() % 4, 0, b.start);
    assert.equal(local.getMinutes(), 0, b.start);
  }
});

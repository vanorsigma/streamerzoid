import assert from 'node:assert/strict';
import test from 'node:test';
import { formatTickerValue, nextTickerPrice } from './ticker.ts';

test('formatTickerValue renders integers, decimals and bad data', () => {
  assert.equal(formatTickerValue(84), '84');
  assert.equal(formatTickerValue(64.2), '64.20');
  assert.equal(formatTickerValue(Number.NaN), '—');
});

test('nextTickerPrice tracks direction from the previous tick', () => {
  assert.deepEqual(nextTickerPrice(undefined, 10), { value: 10, up: true });
  assert.deepEqual(nextTickerPrice(10, 11), { value: 11, up: true });
  assert.deepEqual(nextTickerPrice(11, 9), { value: 9, up: false });
  assert.deepEqual(nextTickerPrice(9, 9), { value: 9, up: true });
});

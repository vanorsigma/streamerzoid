import assert from 'node:assert/strict';
import test from 'node:test';
import { calculateKarmaPlacement } from './karmaModel.ts';

test('calculateKarmaPlacement fits the scale inside the widget box and centers its bounds', () => {
  assert.deepEqual(
    calculateKarmaPlacement(
      { minX: -20, minY: 0, width: 105, height: 64 },
      { karmaX: 960, karmaY: 160, karmaWidth: 525, karmaHeight: 320 }
    ),
    { scale: 5, x: 797.5, y: 0 }
  );
});

test('calculateKarmaPlacement uses the tighter axis', () => {
  assert.deepEqual(
    calculateKarmaPlacement(
      { minX: 0, minY: 0, width: 100, height: 80 },
      { karmaX: 960, karmaY: 200, karmaWidth: 500, karmaHeight: 200 }
    ),
    { scale: 2.5, x: 835, y: 100 }
  );
});

test('calculateKarmaPlacement survives an empty bounds rect', () => {
  assert.deepEqual(
    calculateKarmaPlacement(
      { minX: 0, minY: 0, width: 0, height: 0 },
      { karmaX: 960, karmaY: 160, karmaWidth: 525, karmaHeight: 320 }
    ),
    { scale: 0, x: 960, y: 160 }
  );
});

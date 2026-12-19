import test from 'node:test';
import assert from 'node:assert/strict';
import {readMotionPreference, shouldUseLightEffects} from '../src/abyss/motionPreference.ts';
import {fmt, signed, quantity} from '../src/abyss/format.ts';

const low = {deviceMemory: 4, hardwareConcurrency: 4};
const high = {deviceMemory: 8, hardwareConcurrency: 16};

test('new profiles and unrecognised preferences use automatic selection', () => {
  for (const value of [null, '', 'old', 'auto']) {
    const mode = readMotionPreference(value);
    assert.equal(mode, 'auto');
    assert.equal(shouldUseLightEffects(mode, low), true);
    assert.equal(shouldUseLightEffects(mode, high), false);
  }
});

test('automatic light mode requires both low memory and few logical processors', () => {
  assert.equal(shouldUseLightEffects('auto', {deviceMemory: 2, hardwareConcurrency: 2}), true);
  for (const hints of [{}, {hardwareConcurrency: 4}, {deviceMemory: 4},
    {...low, hardwareConcurrency: 8}, {...low, deviceMemory: 8},
    {...low, deviceMemory: 0}, {...low, hardwareConcurrency: -1}]) {
    assert.equal(shouldUseLightEffects('auto', hints), false);
  }
});

test('explicit effects choices override the device and can be reset to auto', () => {
  for (const hints of [low, high, {}]) {
    assert.equal(shouldUseLightEffects(readMotionPreference('full'), hints), false);
    assert.equal(shouldUseLightEffects(readMotionPreference('light'), hints), true);
  }
  assert.equal(shouldUseLightEffects(readMotionPreference('auto'), low), true);
});

test('formatters can alternate precision without changing amounts, signs or unknown values', () => {
  for (const d of [2, 0, 8, 1, 2]) {
    const formatted = (1234.56789).toLocaleString('zh-CN', {minimumFractionDigits: d, maximumFractionDigits: d});
    assert.equal(fmt('1234.56789', d), formatted);
    assert.equal(signed(1234.56789, d), '+' + formatted);
    assert.equal(signed(-1234.56789, d), '-' + formatted);
  }
  assert.equal(fmt(null), '—');
  assert.equal(fmt(0), '0.00');
  assert.equal(quantity('0.00000001'), '0.00000001');
});

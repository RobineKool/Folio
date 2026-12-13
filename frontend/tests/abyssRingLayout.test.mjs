import test from 'node:test';
import assert from 'node:assert/strict';
import {leaderPoints, ringLabels, ringSegments, RING, RING_VIEW} from '../src/abyss/pages/overview/ringLayout.ts';

const labels = values => {
  const groups = values.map((value, i) => ({key: String(i), label: '分类 ' + i, value, color: '#fff'}));
  const total = values.reduce((sum, value) => sum + value, 0);
  return ringLabels(ringSegments(groups, total), total);
};

function distanceToSegment(a, b) {
  const [x, y] = a.map(n => n - RING.center);
  const [dx, dy] = b.map((n, i) => n - a[i]);
  const length2 = dx * dx + dy * dy;
  const t = length2 ? Math.max(0, Math.min(1, -(x * dx + y * dy) / length2)) : 0;
  return Math.hypot(x + t * dx, y + t * dy);
}

test('crowded labels never send their leaders through the ring, including an expanded segment', () => {
  for (const values of [[40.5, 31.1, 9.1, 7.4, 5.6, 4, 2.4], [91, 3, 2, 1, 1, 1, 1], [60, 20, 6, 5, 4, 3, 2], Array(12).fill(1)]) {
    for (const label of labels(values)) for (const expanded of [false, true]) {
      const points = leaderPoints(label, expanded);
      const outerRadius = RING.radius + RING.stroke / 2 + (expanded ? 9 : 0);
      for (let i = 1; i < points.length; i++) {
        assert.ok(distanceToSegment(points[i - 1], points[i]) > outerRadius + 1,
          `${values}: leader ${label.key} crosses the ring at segment ${i}`);
      }
    }
  }
});

test('labels clustered near either end stay in the chart and do not overlap vertically', () => {
  for (const values of [[98, 1, .5, .3, .1, .1], [50, 25, 12, 6, 4, 2, 1], [25, 25, 25, 25], Array(15).fill(1)]) {
    const marks = labels(values);
    for (const side of [-1, 1]) {
      const column = marks.filter(label => label.side === side).sort((a, b) => a.y - b.y);
      column.forEach((label, i) => {
        const height = label.small ? 31 : 58;
        const top = RING_VIEW.top + label.y * RING_VIEW.scale - (label.small ? 16 : 27);
        assert.ok(top >= 0 && top + height <= 320, `label ${label.key} is outside the ring area`);
        if (i) assert.ok((label.y - column[i - 1].y) * RING_VIEW.scale >= height,
          `labels ${column[i - 1].key} and ${label.key} overlap`);
      });
    }
  }
});

test('many categories retain their full allocation through the remainder label', () => {
  const marks = labels([30, 20, 10, 10, 5, 5, 5, 5, 5, 5]);
  assert.equal(marks.length, 7);
  assert.equal(marks.find(label => label.key === null).text, '其他 4 类');
  assert.ok(Math.abs(marks.reduce((sum, label) => sum + label.share, 0) - 1) < 1e-12);
});

test('sub-percent holdings retain a hoverable arc centered on their share', () => {
  const groups = [99.8, .2].map((value, i) => ({key: String(i), label: String(i), value, color: '#fff'}));
  const [, small] = ringSegments(groups, 100);
  assert.ok(small.len > 0 && small.len < 2);
  assert.ok(Math.abs((small.start + small.len * .18) * Math.PI / 180 - small.mid) < 1e-9);
});

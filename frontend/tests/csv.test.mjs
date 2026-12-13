import test from 'node:test';
import assert from 'node:assert/strict';
import { csvCell } from '../src/csv.ts';

test('escapes quotes, comma and line breaks without losing source text', () => {
  assert.equal(csvCell('A,"B"\nC'), '"A,""B""\nC"');
});
test('neutralizes formula prefixes including whitespace tricks', () => {
  for (const input of ['=1+1', '+1+1', '-1+1', '@SUM(A1)', '\t=1+1', ' \r\n=HYPERLINK("x")']) {
    assert.ok(csvCell(input).startsWith('"\''));
  }
});
test('preserves ordinary numeric and Chinese holding values', () => {
  assert.equal(csvCell('0.1955'), '"0.1955"');
  assert.equal(csvCell('货币基金'), '"货币基金"');
  assert.equal(csvCell(null), '""');
});

import test from 'node:test';
import assert from 'node:assert/strict';
import {journalOrigins, realizedTotals, signedAmount, magnitude, netSale, localDay} from '../src/realizedPnl.ts';

test('same-name accounts share stable picker and history labels even after closing positions', () => {
  const a = {account_id: 'local-1abc123', account: '长期', source: 'demo', partition_label: '现货', symbol: 'DEMO'};
  const b = {...a, account_id: 'local-2abc123'};
  const names = {demo: '示例'};
  const expected = 'DEMO · 示例 · 长期 · 现货';
  const single = journalOrigins([a, {...a, symbol: 'MORE'}, {...b, source: 'other'}], [{location: a}], names);
  assert.equal(single(a), expected);
  const live = journalOrigins([b, a], [], names);
  assert.equal(live(a, '样例'), '#1abc123 · 样例 · ' + expected);
  assert.equal(live(b), '#2abc123 · ' + expected);
  for (const rows of [[b], []]) {
    const history = journalOrigins(rows, [{location: null}, {location: a}, {location: b}], names);
    assert.equal(history(a), live(a));
    assert.equal(history(b), live(b));
  }
  const mixed = journalOrigins([a], [{location: {...b, account_id: 'local-123456'}}], names);
  assert.equal(mixed(a), '#abc123 · ' + expected);
});

test('sums each currency independently, preserving sub-cent digits and signs', () => {
  const results = realizedTotals([
    {currency:'USD', amount:'9007199254740993.002'},
    {currency:'USD', amount:'-9007199254740993.001'},
    {currency:'USD', amount:'0'},
    {currency:'CNY', amount:'-2'},
  ], 'USD');
  assert.equal(results.selected.length, 3);
  assert.equal(signedAmount(results.net), '+0.001');
  assert.equal(signedAmount(results.loss), '-9,007,199,254,740,993.001');
  assert.equal(signedAmount('0'), '0.00');
});

test('sale preview requires explicit fees, including zero', () => {
  assert.equal(netSale('100', '1.5'), '98.5');
  assert.equal(netSale('0.1', '0.2'), '-0.1');
  assert.equal(netSale('0.1', '0.1'), '0');
  assert.equal(netSale('-1.00000001', '0'), '-1.00000001');
  assert.equal(netSale(null, '0'), null);
  for (const bad of ['-3', '+2', 'NaN', '', '1e60', '.']) {
    assert.equal(magnitude(bad), null);
    assert.equal(netSale('4', bad), null);
  }
  assert.equal(magnitude(' .50 '), '0.5');
  assert.match(localDay(), /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/);
});

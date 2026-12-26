import test from 'node:test';
import assert from 'node:assert/strict';
import {ALL_CURRENCIES, journalOrigins, realizedView, signedAmount, magnitude, netSale, localDay} from '../src/realizedPnl.ts';
import {withAccountTags} from '../src/accountTags.ts';
import {holdingLocation} from '../src/portfolioGrouping.ts';
import {partitionChoices, partitionRows} from '../src/partitionProjection.ts';

test('holdings keep the same account tag through filtering, partition selection and cost review', () => {
  const a = {account_id:'a123456', source:'demo', account:'同名', symbol:'SAIL', partition_name:'主仓', partition_key:'left'};
  const b = {...a, account_id:'b123456', partition_key:'right'};
  const [first, second, single] = withAccountTags([a, b, {...a, account:'备用', account_id:'c123456'}]);
  assert.equal(single.accountTag, undefined);
  assert.equal(first.account, a.account);
  assert.equal(a.accountTag, undefined);
  const origin = journalOrigins([a,b], [], {});
  for (const h of [first, second]) {
    const [part] = partitionRows([first,second], h.partition_key);
    const choice = partitionChoices([first,second]).find(c => c.key === h.partition_key);
    const prefix = '#' + h.account_id + ' · ';
    assert.ok(holdingLocation(part, {}).startsWith(prefix));
    assert.ok(choice.label.startsWith(prefix));
    assert.ok(origin(h).startsWith(prefix));
  }
});

test('cross-platform names remain distinguishable even with matching account suffixes and platform labels', () => {
  const names = {'custom.a':'模拟平台 A', 'custom.b':'模拟平台 B'};
  const a = {account_id:'abc012345', account:'长期账户', source:'custom.a', partition_label:'主仓', symbol:'SAIL'};
  const b = {...a, account_id:'xyz012345', source:'custom.b'};
  const [left, right] = withAccountTags([a, b]);
  assert.equal(left.accountTag, '#c012345');
  assert.equal(right.accountTag, '#z012345');
  assert.match(holdingLocation(left, names), /模拟平台 A/);
  assert.match(holdingLocation(right, names), /模拟平台 B/);
  const sameNames = {...names, 'custom.b':names['custom.a']};
  assert.notEqual(holdingLocation(left, sameNames), holdingLocation(right, sameNames));
  const origin = journalOrigins([b], [{location: a}], sameNames);
  assert.ok(origin(a).startsWith(left.accountTag));
  assert.ok(origin(b).startsWith(right.accountTag));
});

test('same-name accounts share stable picker and history labels even after closing positions', () => {
  const a = {account_id: 'local-1abc123', account: '长期', source: 'demo', partition_label: '现货', symbol: 'DEMO'};
  const b = {...a, account_id: 'local-2abc123'};
  const names = {demo: '示例'};
  const expected = 'DEMO · 示例 · 长期 · 现货';
  const single = journalOrigins([a, {...a, symbol: 'MORE'}], [{location: a}], names);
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
  const results = realizedView([
    {currency:'USD', amount:'9007199254740993.002'},
    {currency:'USD', amount:'-9007199254740993.001'},
    {currency:'USD', amount:'0'},
    {currency:'CNY', amount:'-2'},
  ], 'USD');
  assert.equal(results.selected.length, 3);
  assert.equal(signedAmount(results.totals[0].net), '+0.001');
  assert.equal(signedAmount(results.totals[0].loss), '-9,007,199,254,740,993.001');
  assert.equal(signedAmount('0'), '0.00');
});

test('all currencies preserve date order and show separate exact totals, base first', () => {
  const rows = [
    {currency:'USD', amount:'1.01'}, {currency:'CNY', amount:'80'},
    {currency:'USD', amount:'-0.11'}, {currency:'CNY', amount:'-115'},
  ];
  const view = realizedView(rows, 'CNY', ALL_CURRENCIES);
  assert.deepEqual(view.selected, rows);
  assert.deepEqual(view.totals, [
    {currency:'CNY', gain:'80', loss:'-115', net:'-35'},
    {currency:'USD', gain:'1.01', loss:'-0.11', net:'0.9'},
  ]);
  assert.equal(realizedView(rows, 'CNY').selectedUnit, 'CNY');
  assert.equal(realizedView(rows, 'CNY', 'USD').selected.length, 2);
});

test('the base is selectable without entries and ALL is a currency distinct from the all filter', () => {
  const rows = [{currency:'ALL', amount:'4'}, {currency:'USD', amount:'-3'}];
  for (const filter of ['', 'SGD']) {
    const view = realizedView(rows, 'HKD', filter);
    assert.equal(view.selectedUnit, 'HKD');
    assert.deepEqual(view.units, ['HKD', 'ALL', 'USD']);
    assert.deepEqual(view.selected, []);
  }
  assert.equal(realizedView(rows, 'HKD', 'ALL').selected.length, 1);
  assert.equal(realizedView(rows, 'HKD', ALL_CURRENCIES).totals.length, 2);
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

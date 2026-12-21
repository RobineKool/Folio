import {test} from 'node:test';
import assert from 'node:assert/strict';
import {partitionCount,partitionChoices,partitionRows,partitionParts} from '../src/partitionProjection.ts';

const rows=[
  {id:'spot',partition_key:'现货',quantity:'0.00000001'},
  {id:'other',quantity:'7'},
  {id:'earn',partition_key:'理财',quantity:'5',partition_total:{partition_members:['earn','spot'],quantity:'5.00000001'}},
  {id:'stock',partition_key:'资金',quantity:'0.25'}
];
test('overview renders one position and keeps editable partition members',()=>{
 const all=partitionRows(rows);
 assert.deepEqual(all.map(h=>h.id),['other','earn','stock']);
 assert.equal(all[1].quantity,'5.00000001');
 assert.deepEqual(partitionParts(all[1]),[rows[2],rows[0]]);
 assert.deepEqual(partitionRows(rows,'现货'),[rows[0]]);
 assert.deepEqual(partitionRows(rows,'理财'),[rows[2]]);
 assert.deepEqual(partitionRows(rows,'资金'),[rows[3]]);
 assert.equal(partitionRows(rows.slice(1))[1].quantity,'5');
});

test('partition names are data, never global switches between providers or accounts',()=>{
 const values=[
  {id:'a',account_id:'a',account:'主账户',partition_key:'a-other',partition_name:'自定义'},
  {id:'b',account_id:'b',account:'备用账户',partition_key:'b-other',partition_name:'自定义'},
  {id:'c',account_id:'a',account:'主账户',partition_key:'a-other',partition_name:'自定义'},
  {id:'manual'}
 ];
 assert.deepEqual(partitionChoices(values),[
  {key:'a-other',label:'主账户 · 自定义'},{key:'b-other',label:'备用账户 · 自定义'}
 ]);
 assert.deepEqual(partitionRows(values,'a-other'),[values[0],values[2]]);
 assert.deepEqual(partitionRows(values),values);
 assert.deepEqual(partitionChoices([values[3]]),[]);
});


test('a shared logical partition is counted once across separate physical balances',()=>{
  const sources = ['one','two','three','four'].map(id=>({id}));
  assert.equal(partitionCount(sources, [
    {snapshot_id:'one',partition_key:'a'},
    {snapshot_id:'two',partition_key:'a'},
    {snapshot_id:'three',partition_key:'b'}
  ]),3);
});

test('empty inventory and populated inventory in one display group count once',()=>{
  const sources=[{id:'empty',partition_key:'a'},{id:'filled',partition_key:'a'},{id:'cash'}];
  assert.equal(partitionCount(sources, []),2);
});

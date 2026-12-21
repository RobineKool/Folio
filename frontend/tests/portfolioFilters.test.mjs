import test from 'node:test';
import assert from 'node:assert/strict';
import {smallHoldingIds, mainHoldings} from '../src/portfolioFilters.ts';
const row=(id,instrument,value)=>({id,instrument_id:instrument,symbol:instrument,threshold_values:{CNY:value}});
const filter={enabled:true,amount:'100',currency:'CNY'};
test('ordinary holdings and exports omit only confirmed hidden receipts',()=>{
 const rows=[{id:'matched',symbol:'LDBTC',hidden_by_default:true},
  {id:'pending',symbol:'LDETH',hidden_by_default:false},{id:'unknown',symbol:'LDOTHER'},
  {id:'earn',symbol:'BTC'},{id:'equity',excluded:true}];
 assert.deepEqual(mainHoldings(rows).map(h=>h.id),['pending','unknown','earn','equity']);
 assert.equal(rows.length,5);
});
test('threshold applies to combined instrument value across accounts',()=>{
 const rows=[row('1','BTC','60'),row('2','BTC','60'),row('3','ETH','99')];
 assert.deepEqual([...smallHoldingIds(rows,filter)],['3']);
});
test('missing values and exactly equal threshold stay visible',()=>{
 const rows=[row('1','A',null),row('2','A','1'),row('3','B','100'),row('4','C','99.99')];
 assert.deepEqual([...smallHoldingIds(rows,filter)],['4']);
});
test('disabled, invalid, or missing currency cannot hide holdings',()=>{
 const rows=[row('1','A','1')];
 for(const update of [{enabled:false},{amount:'NaN'},{amount:'-2'},{currency:'USD'}])assert.equal(smallHoldingIds(rows,{...filter,...update}).size,0);
});
test('rounding adjustments and excluded duplicates stay visible',()=>{
 const rows=[{...row('1','ROUNDING.USD','0.01'),row_kind:'adjustment'},{...row('2','A','1'),excluded:true}];
 assert.equal(smallHoldingIds(rows,filter).size,0);
});

test('normal tickers sharing a statement prefix still follow the ordinary value filter',()=>{
 const rows=[row('a','ROUNDING.A','0.01'),row('b','ROUNDING','0.01')];
 assert.deepEqual([...smallHoldingIds(rows,filter)],['a','b']);
});

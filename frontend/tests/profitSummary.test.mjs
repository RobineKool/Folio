import {test} from 'node:test';
import assert from 'node:assert/strict';
import {profitSummary, platformProfitLabel} from '../src/profitSummary.ts';

test('reported profit keeps the independent provider and only falls back to the historical web source',()=>{
 assert.equal(platformProfitLabel({source:'custom.sample-fund',method:'connector',reported_returns:{provider:'演练基金'}}),'演练基金同步');
 assert.equal(platformProfitLabel({source:'custom.sample-fund',method:'connector',reported_returns:{provider:'  演练基金  '}}),'演练基金同步');
 assert.equal(platformProfitLabel({source:'licaitong',method:'web'}),'理财通同步');
 for(const r of [{source:'custom.sample-fund',method:'connector'},{source:'licaitong',method:'manual'},{source:'manual',method:'manual',reported_returns:{provider:' '}}]){
  assert.equal(platformProfitLabel(r),'来源同步');
 }
});

const row={id:'one',symbol:'AAA',category:'stock',unrealized:'20',pnl_basis:'100'};
test('group percentages use summed bases rather than averaging percentages',()=>{
 const result=profitSummary([row,{...row,unrealized:'30',pnl_basis:'200',pnl_rate_estimated:true}]);
 assert.equal(result.amount,50);assert.equal(result.percent,50/300*100);assert.equal(result.estimated,true);
});
test('hidden, excluded, cash and rounding rows cannot add profit twice',()=>{
 const result=profitSummary([row,{...row,excluded:true},{...row,hidden_by_default:true},{...row,category:'cash'},{...row,symbol:'ROUNDING.USD',row_kind:'adjustment'}]);
 assert.equal(result.amount,20);assert.equal(result.count,1);assert.equal(result.percent,20);
});
test('missing amounts are partial, zero is known and nonpositive bases have no rate',()=>{
 const partial=profitSummary([row,{...row,unrealized:null,pnl_basis:null}]);
 assert.equal(partial.count,2);assert.equal(partial.known,1);assert.equal(partial.percent,20);
 const zero=profitSummary([{...row,unrealized:'0'}]);assert.equal(zero.amount,0);assert.equal(zero.percent,0);
 for(const pnl_basis of [null,'0','-1'])assert.equal(profitSummary([{...row,pnl_basis}]).percent,null);
 assert.equal(profitSummary([{...row,unrealized:null}]).amount,null);
});

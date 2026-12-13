import {before,after,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,PoolCostRows,PoolFlowRows,confirmationBody;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({PoolCostRows,PoolFlowRows,confirmationBody}=await server.ssrLoadModule('/src/ConnectorCosts.tsx'));
});
after(async()=>{await server?.close()});
function report(){return {id:'report',connection_revision:'connection-rev',stale:false,rows:[{basis_revision:'basis-rev',used_counter:false,blockers:[],applied_cost:null,
 computation:{asset:'TEST',trades:1,rewards:'0.00000000000000000000001',quantity:'1.1234567890123456789012345678901234',
 accounted_quantity:'1.1234567890123456789012345678901234',quantity_complete:true,candidate_cost:'100.1234567890123456789012345678',issues:[]}}]}}
const render=(component,props)=>renderToStaticMarkup(createElement('table',{},createElement('tbody',{},createElement(component,props))));
test('financial decimals remain exact and proposed costs remain unconfirmed',()=>{
 const value=report();const html=render(PoolCostRows,{report:value,busy:false,onChoose:()=>{}});
 assert.match(html,/1\.1234567890123456789012345678901234/);assert.match(html,/100\.1234567890123456789012345678/);
 assert.match(html,/待确认范围/);assert.match(html,/核对并应用/);assert.doesNotMatch(html,/已确认基线/);
});
test('partial explained quantities and missing cost are shown as unknown',()=>{
 const value=report();value.rows[0].computation.quantity_complete=false;value.rows[0].computation.candidate_cost=null;
 value.rows[0].computation.accounted_quantity='9999999';value.rows[0].computation.issues=[{code:'unknown_fee'}];
 const html=render(PoolCostRows,{report:value,busy:false,onChoose:()=>{}});
 assert.match(html,/未知（仅有部分已解释数量）/);assert.match(html,/费用未知/);assert.doesNotMatch(html,/9999999|核对并应用/);
});
test('stale reports and manual cost locks disable confirmation while explicit zero remains known',()=>{
 const value=report();value.stale=true;value.rows[0].applied_cost='0';value.rows[0].blockers=['manual_cost'];
 const html=render(PoolCostRows,{report:value,busy:false,onChoose:()=>{}});
 assert.match(html,/已确认基线/);assert.match(html,/已有锁定的人工成本/);assert.match(html,/disabled=""/);assert.doesNotMatch(html,/核对并应用/);
});
test('confirmation carries report, connection and baseline revisions without rounding manual input',()=>{
 const value=report();const action={report:value,row:value.rows[0],mode:'manual'};
 const amount='1.1234567890123456789012345678901234';
 assert.deepEqual(confirmationBody(action,amount),{report_id:'report',connection_revision:'connection-rev',expected_basis_revision:'basis-rev',
  asset:'TEST',mode:'manual',cost:amount,confirmed:true});
 assert.equal(confirmationBody({...action,mode:'history'},amount).cost,null);
});
test('fee evidence distinguishes unknown, explicit zero and multiple currencies',()=>{
 const base={time:1767225600000,kind:'buy',asset:'<img src=x>',quantity:'0.123456789012345678901234567890',amount:null};
 const html=render(PoolFlowRows,{events:[{...base,id:'a',fees:null},{...base,id:'b',fees:[]},
  {...base,id:'c',fees:[{asset:'TEST',quantity:'0'},{asset:'USDT',quantity:'0.01'}]}]});
 assert.match(html,/未知/);assert.match(html,/已确认无费用/);assert.match(html,/0 TEST、0.01 USDT/);
 assert.match(html,/0.123456789012345678901234567890/);assert.match(html,/&lt;img src=x&gt;/);assert.doesNotMatch(html,/<img/);
});
test('large activity sets are paged without omitting the last record',()=>{
 const events=Array.from({length:205},(_,i)=>({id:String(i),time:1767225600000,asset:`ASSET${i}`,quantity:'1',amount:null,fees:[],kind:'reward'}));
 const first=render(PoolFlowRows,{events});assert.equal((first.match(/<tr>/g)||[]).length,100);assert.doesNotMatch(first,/ASSET100/);
 const last=render(PoolFlowRows,{events,page:2});assert.equal((last.match(/<tr>/g)||[]).length,5);assert.match(last,/ASSET204/);assert.doesNotMatch(last,/ASSET199/);
});

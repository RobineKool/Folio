import {setPlatformNames as registerPlatforms} from '../src/portfolioGrouping.ts';
registerPlatforms([{"id": "binance_earn", "name": "币安"}, {"id": "usmart", "name": "盈立 SG"}, {"id": "licaitong", "name": "微信理财通"}, {"id": "binance_spot", "name": "币安"}]);
import test from 'node:test';
import assert from 'node:assert/strict';
import {holdingsTree, holdingTotal, groupLabel, groupBucket, allocationGroups, availableGroupModes, selectAllocation, detailTitle, allocationTooltip, groupModes, tooltipPosition, positionAllocationTooltip} from '../src/portfolioGrouping.ts';

const row=(id,source,changes={})=>({id,source,symbol:'BTC',instrument_id:'crypto:BTC',name:'BTC',category:'crypto',risk:'high',currency:'USD',exposure_label:'加密资产',liquidity:'investment',base_value:'54',...changes});
const rows=[row('earn','binance_earn'),row('stock','usmart',{symbol:'TSLA',instrument_id:'us:TSLA',category:'stock',base_value:'70',exposure_label:'美元相关'}),row('fund','licaitong',{symbol:'017641',instrument_id:'fund:017641',category:'equity_fund',risk:'medium',currency:'CNY',base_value:'100',exposure_label:'美元相关'}),row('spot','binance_spot',{base_value:'6'}),row('unknown','manual',{symbol:'UNKNOWN',instrument_id:'unknown',base_value:null,exposure_label:'待确认'})];

test('long tooltips stay inside the viewport even when chart is partly offscreen',()=>{
 for(const [origin,point,size,viewport] of [[{left:390,top:-30},[190,120],[420,440],[1900,940]],[{left:10,top:200},[250,120],[340,400],[390,844]],[{left:800,top:700},[190,120],[420,440],[1300,940]]]){
  const [x,y]=tooltipPosition(point,size,origin,viewport);
  assert.ok(x+origin.left>=12&&x+origin.left+size[0]<=viewport[0]-12);
  assert.ok(y+origin.top>=12&&y+origin.top+size[1]<=viewport[1]-12);
 }
});

test('allocation overlay stays on physical pixels at fractional zoom and scrolled chart origins',()=>{
 for(const ratio of [1,1.25,1.5,1.75,2]){
  for(const origin of [{left:140.5,top:1243.4167},{left:140.5,top:-31.3333}]){
   const styles=new Map(),size=[420,440],viewport=[1100,800];
   positionAllocationTooltip([200.37,120.23],size,origin,viewport,{style:{setProperty:(k,v)=>styles.set(k,v)}},ratio);
   const [x,y]=['--allocation-tooltip-x','--allocation-tooltip-y'].map(key=>parseFloat(styles.get(key)));
   for(const value of [x,y]) assert.ok(Math.abs(value*ratio-Math.round(value*ratio))<1e-8);
   assert.ok(x>=12&&y>=12&&x+size[0]<=viewport[0]-12&&y+size[1]<=viewport[1]-12);
  }
 }
});

test('every dimension groups each visible position once, under platform unless platform is root',()=>{
 for(const mode of Object.keys(groupModes)){
  const tree=holdingsTree([...rows,row('ld','binance_spot',{symbol:'LDBTC',hidden_by_default:true,excluded:true})],mode);
  const leaves=tree.flatMap(root=>root.children.length?root.children.flatMap(child=>child.rows):root.rows);
  assert.deepEqual(leaves.map(h=>h.id).sort(),rows.map(h=>h.id).sort());
  assert.equal(tree.reduce((n,b)=>n+b.value,0),230);
  assert.equal(tree.reduce((n,b)=>n+b.pending,0),1);
  assert.ok(tree.every(b=>mode==='platform'?b.children.length===0:b.children.length>0));
 }
 const usd=holdingsTree(rows,'exposure').find(b=>b.label==='美元相关');
 assert.deepEqual(usd.children.map(b=>b.label),['微信理财通','盈立 SG']);
 assert.equal(holdingsTree(rows,'platform').find(b=>b.label==='币安').rows.length,2);
});

test('slice filtering and titles agree without modifying chart data',()=>{
 const selected=selectAllocation(rows,'liquidity','高风险投资');
 assert.deepEqual(selected.map(h=>h.id),['earn','stock','spot','unknown']);
 assert.equal(holdingTotal(selected),130);
 assert.equal(holdingTotal(rows),230);
 assert.equal(detailTitle('liquidity','高风险投资'),'高风险明细');
 assert.equal(detailTitle('exposure',null),'按主要敞口明细');
 assert.deepEqual(selectAllocation(rows,'liquidity',null),rows);
 assert.deepEqual(selectAllocation(rows,'category','不存在'),[]);
 assert.equal(groupLabel(row('cash','cash',{liquidity:'cash',risk:'low'}),'liquidity'),'现金 / 现金等价物');
});

test('tooltip shows total-asset weights and aggregates one instrument across platforms',()=>{
 const html=allocationTooltip('加密资产',[row('a','binance_earn'),row('b','manual',{base_value:'6'})],'USD',1000,200);
 assert.match(html,/占图表范围 30\.0%/);
 assert.match(html,/占总资产/);
 assert.match(html,/组内占比/);
 assert.match(html,/100\.0%/);
 assert.match(html,/6\.0%/);
 assert.equal((html.match(/<strong>BTC<\/strong>/g)||[]).length,1);
 assert.match(html,/币安 \/ 其他平台/);
 assert.doesNotMatch(html,/NaN|Infinity/);
});

test('group weights only use valued contributions when one instrument is partially priced',()=>{
 const html=allocationTooltip('组合',[
  row('first','manual',{base_value:'60'}),row('pending','usmart',{base_value:null}),
  row('second','manual',{symbol:'NEXT',name:'NEXT',instrument_id:'other:NEXT',base_value:'40'}),
  row('hidden','manual',{hidden_by_default:true,base_value:'500'}),
 ],'USD',400,200);
 assert.match(html,/占图表范围 50\.0% · 3 项持仓/);
 assert.match(html,/60\.00<small>另有 1 项待估值<\/small><\/td><td>60\.0%<\/td><td>15\.0%/);
 assert.match(html,/40\.00<\/td><td>40\.0%<\/td><td>10\.0%/);
});

test('tooltip escapes external labels, excludes duplicates, and keeps missing valuations unknown',()=>{
 const html=allocationTooltip('<script>',[row('a','manual',{name:'<img src=x onerror=alert(1)>',base_value:null}),row('duplicate','binance_spot',{symbol:'LDBTC',excluded:true,base_value:'999'})],'<USD>',0,0);
 assert.doesNotMatch(html,/<script>|<img|LDBTC|999|NaN|Infinity/);
 assert.match(html,/&lt;script&gt;/);
 assert.match(html,/&lt;img/);
 assert.match(html,/待估值/);
 assert.equal(holdingTotal([row('duplicate','manual',{excluded:true})]),0);
});

const tag=(id,name,group_id='strategy')=>({id,name,group_id,group_name:'进攻/防御',color:'blue'});
const attack=tag('a','进攻'),defend=tag('b','防御');
test('custom classification partitions allocation and platform tree including unassigned holdings',()=>{
 const mode='custom:strategy',groups=[{id:'strategy',name:'进攻/防御'},{id:'empty',name:'新分类'}];
 const holdings=[row('a','binance_earn',{custom_tags:[attack],base_value:'30'}),row('b','usmart',{custom_tags:[defend],base_value:'50'}),row('c','licaitong',{custom_tags:[defend],base_value:'10'}),row('d','manual',{custom_tags:[tag('x','长期','other')],base_value:'10'}),row('pending','manual',{base_value:null}),row('ld','binance_spot',{excluded:true,hidden_by_default:true,base_value:'999',custom_tags:[attack]})];
 const buckets=allocationGroups(holdings,mode),tree=holdingsTree(holdings,mode);
 assert.equal(availableGroupModes(groups)[mode],'按进攻/防御');
 assert.equal(detailTitle(mode,null,groups),'按进攻/防御明细');
 assert.equal(detailTitle(mode,'防御',groups),'防御明细');
 assert.deepEqual(buckets.map(b=>[b.label,b.value]),[['防御',60],['进攻',30],['不在分类中',10]]);
 assert.equal(buckets.reduce((n,b)=>n+b.value,0),100);
 assert.equal(buckets.reduce((n,b)=>n+b.value/100*100,0),100);
 assert.deepEqual(tree.find(b=>b.label==='防御').children.map(c=>c.label),['盈立 SG','微信理财通']);
 const unassigned=buckets.find(b=>b.key==='untagged');
 assert.equal(unassigned.pending,1);
 assert.deepEqual(selectAllocation(holdings,mode,unassigned.key).map(h=>h.id),['d','pending']);
 const key=buckets.find(b=>b.label==='防御').key,selected=selectAllocation(holdings,mode,key);
 assert.deepEqual(selected.map(h=>h.id),['b','c']);
 const tooltip=allocationTooltip('防御',selected,'USD',100,100);
 assert.match(tooltip,/占图表范围 60\.0%/);
 assert.match(tooltip,/盈立 SG \/ 微信理财通/);
 assert.equal(allocationGroups(holdings,'custom:empty').length,1);
 assert.equal(allocationGroups(holdings,'custom:empty')[0].label,'不在分类中');
});

test('overlapping tags count once, tag identities survive renames and avoid display-name collisions',()=>{
 const mode='custom:strategy';
 const holdings=[row('a','usmart',{custom_tags:[attack,defend],base_value:'10'}),row('b','binance_earn',{custom_tags:[defend,attack],base_value:'20'}),row('c','manual',{custom_tags:[tag('c','不在分类中')],base_value:'30'}),row('d','manual',{base_value:'40'})];
 const buckets=allocationGroups(holdings,mode);
 assert.equal(buckets.length,3);
 const combination=buckets.find(b=>b.label.endsWith('（多标签）'));
 assert.equal(combination.value,30);
 assert.deepEqual(selectAllocation(holdings,mode,combination.key).map(h=>h.id),['a','b']);
 assert.equal(buckets.reduce((n,b)=>n+b.value,0),holdingTotal(holdings));
 assert.equal(holdingsTree(holdings,mode).flatMap(b=>b.children.flatMap(c=>c.rows)).length,holdings.length);
 const renamed={...holdings[0],custom_tags:[{...attack,name:'积极配置'},defend]};
 assert.equal(groupBucket(renamed,mode).key,combination.key);
 assert.match(groupBucket(renamed,mode).label,/积极配置/);
 assert.equal(selectAllocation([renamed],mode,combination.key).length,1);
 assert.notEqual(groupBucket(holdings[2],mode).key,groupBucket(holdings[3],mode).key);
 assert.equal(groupLabel(holdings[2],mode),'不在分类中（标签）');
 assert.equal(groupLabel(holdings[3],mode),'不在分类中');
});

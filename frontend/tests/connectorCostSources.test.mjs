import {before,after,test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,costSources,CostSourceCards,costWizardStart,startingMethod,defaultScopes,offeredMethods,deferredApiMethod,manifest,LegacyCostReport;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({costSources,CostSourceCards,costWizardStart}=await server.ssrLoadModule('/src/ConnectorCostSources.tsx'));
 ({startingMethod,defaultScopes,offeredMethods,deferredApiMethod}=await server.ssrLoadModule('/src/connectorConfig.ts'));
 ({LegacyCostReport}=await server.ssrLoadModule('/src/CostAutomation.tsx'));
 manifest=JSON.parse(await readFile('../backend/connector_v3/packages/binance/manifest.json','utf8'));
});
after(async()=>{await server?.close()});

test('legacy cost archive keeps amounts and evidence without execution or confirmation controls',()=>{
 const report={at:1760000000000,start:1750000000000,through:1760000000000,pairs:['AAAUSDT'],flow_count:1,
  rows:[{asset:'AAA',trades:1,rewards:'0',quantity:'2',reconstructed_quantity:'2',candidate_cost:'80',applied:false,reason:'Synthetic evidence'},
   {asset:'BBB',trades:1,rewards:'0',quantity:'3',reconstructed_quantity:'3',candidate_cost:'100',applied:true,applied_cost:'90',reason:'Saved basis'}],
  flows:[{id:'flow',kind:'buy',time:1760000000000,asset:'AAA',quantity:'2',amount:'80',fee:'1',fee_asset:'USDT'}]};
 const original=structuredClone(report),html=renderToStaticMarkup(createElement(LegacyCostReport,{report}));
 assert.match(html,/旧版流水记录（只读）/);assert.match(html,/历史候选（未应用）/);assert.match(html,/历史已确认基线/);
 assert.match(html,/80\.00/);assert.match(html,/90\.00/);assert.match(html,/Synthetic evidence/);assert.match(html,/1\.00000000 USDT/);
 assert.doesNotMatch(html,/<button|<input|核对并应用|补录合并成本|同步并核对币安成本/);
 assert.deepEqual(report,original);
});
function provider(){
 const testManifest=structuredClone(manifest);
 testManifest.name='Independent provider';
 testManifest.methods.costs={kind:'api',label:'合成成本方式',scopes:['spot','funding','earn'],
  proof:{activity:{scopes:['spot','funding','earn'],costs:{label:'合成成本池'}}}};
 return {id:'third.party.portfolio',enabled:true,missing:false,manifest:testManifest};
}

test('cost entry points follow declared methods and reuse only their own connections',()=>{
 const adapter=provider();adapter.manifest.methods.history=adapter.manifest.methods.costs;delete adapter.manifest.methods.costs;
 const connections=[{id:'wallet',adapter_id:adapter.id,method:'api',account_id:'a'},
  {id:'pool',adapter_id:adapter.id,method:'history',account_id:'a'},
  {id:'foreign',adapter_id:'different.provider',method:'history',account_id:'a'}];
 const sources=costSources({installed:[adapter]},connections,[{id:'a',name:'Synthetic account'}]);
 assert.equal(sources.length,1);assert.equal(sources[0].method,'history');
 assert.deepEqual(sources[0].connections.map(c=>c.id),['pool']);assert.equal(sources[0].connections[0].account_name,'Synthetic account');
 assert.deepEqual(sources[0].scopes,['现货钱包','资金钱包（非股票）','理财 · Simple Earn']);
});

test('disabled, missing, uninstalled and legacy packages cannot launch cost execution',()=>{
 for(const changes of [{enabled:false},{missing:true},{uninstalled:true}]){
  assert.deepEqual(costSources({installed:[{...provider(),...changes}]},[],[]),[]);
 }
 const old=provider();old.manifest.protocol_version=2;assert.deepEqual(costSources({installed:[old]},[],[]),[]);
 const wallet=provider();delete wallet.manifest.methods.costs;assert.deepEqual(costSources({installed:[wallet]},[],[]),[]);
 assert.deepEqual(costSources({installed:[]},[],[]),[]);
});

test('new wizard hides deferred API methods while a retained method remains discoverable',()=>{
 assert.equal(startingMethod(manifest,'costs'),'api');
 assert.deepEqual(defaultScopes(manifest.methods[startingMethod(manifest,'costs')]),['spot','funding','earn','stocks']);
 assert.deepEqual(offeredMethods(manifest).map(([id])=>id),['api']);
 assert.deepEqual(offeredMethods(manifest,'stock_history').map(([id])=>id),['api','stock_history']);
 assert.equal(startingMethod(manifest),'api');assert.equal(startingMethod(manifest,'removed-method'),'api');
 assert.equal(startingMethod(manifest,'toString'),'api');
});

test('unfinished sources return to credentials and consent before any preview',()=>{
 const source={method:'history'};
 assert.deepEqual(costWizardStart(source),{initialMethod:'history',initialAccount:undefined,initialConnection:undefined,initialStep:0});
 const connection={id:'pool',account_id:'account',verified:false};
 assert.deepEqual(costWizardStart(source,connection),{initialMethod:'history',initialAccount:'account',initialConnection:'pool',initialStep:2});
 assert.equal(costWizardStart(source,{...connection,verified:true}).initialStep,3);
});

test('source cards expose first-cost consent and running versus unverified accounts',()=>{
 const adapter=provider();const connections=[{id:'ready',adapter_id:adapter.id,method:'costs',account_id:'a',verified:true,running:false},
  {id:'pending',adapter_id:adapter.id,method:'costs',account_id:'b',verified:false,running:false},
  {id:'running',adapter_id:adapter.id,method:'costs',account_id:'c',verified:true,running:true}];
 const sources=costSources({installed:[adapter]},connections,[{id:'a',name:'Account A'},{id:'b',name:'Account B'},{id:'c',name:'Account C'}]);
 const html=renderToStaticMarkup(createElement(CostSourceCards,{sources,onConfigure:()=>{}}));
 assert.match(html,/暂不提供新建入口/);assert.match(html,/首次成本仍需.*单独确认/);
 assert.match(html,/Account A · 已核对/);assert.match(html,/Account B · 待核对/);assert.match(html,/Account C · 正在读取/);
 assert.match(html,/继续配置/);assert.match(html,/读取并核对/);assert.match(html,/disabled=""/);assert.doesNotMatch(html,/>配置账户</);
 assert.doesNotMatch(html,/同步并核对币安成本|自动开启|\/sync\/binance/);
});

test('provider and account names are escaped without interpreting them as markup',()=>{
 const adapter=provider();adapter.manifest.name='<img src=x>';adapter.manifest.methods.costs.proof.activity.costs.label='<script>run()</script>';
 const sources=costSources({installed:[adapter]},[{id:'c',adapter_id:adapter.id,method:'costs',account_id:'a'}],[{id:'a',name:'<button>Account</button>'}]);
 const html=renderToStaticMarkup(createElement(CostSourceCards,{sources,onConfigure:()=>{}}));
 assert.match(html,/&lt;img src=x&gt;/);assert.match(html,/&lt;script&gt;/);assert.match(html,/&lt;button&gt;Account/);
 assert.doesNotMatch(html,/<img|<script>/);
 assert.equal(renderToStaticMarkup(createElement(CostSourceCards,{sources:[],onConfigure:()=>{}})),'');
});


test('advanced API creation is deferred by signed semantics for arbitrary provider IDs',()=>{
 const adapter=provider();
 assert.deepEqual(costSources({installed:[adapter]},[],[]),[]);
 assert.equal(deferredApiMethod(adapter.manifest.methods.costs),true);
 assert.equal(deferredApiMethod(adapter.manifest.methods.stock_history),true);
 assert.equal(deferredApiMethod(adapter.manifest.methods.api),false);
 const file={...adapter.manifest.methods.costs,kind:'file'};
 assert.equal(deferredApiMethod(file),false);
 const only={methods:{history:adapter.manifest.methods.costs}};
 assert.deepEqual(offeredMethods(only),[]);
 assert.deepEqual(offeredMethods(only,'history').map(([id])=>id),['history']);
});

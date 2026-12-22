import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,adapterTasks,groupAccounts,connectionBody,connectionDisplayName,AccountManager,AccountWizard;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({adapterTasks,groupAccounts,connectionDisplayName}=await server.ssrLoadModule('/src/adapterAccounts.ts'));
 ({connectionBody}=await server.ssrLoadModule('/tests/fixtures/LegacyAdapterV2.tsx'));
 ({AccountManager}=await server.ssrLoadModule('/src/AccountManager.tsx'));
 ({AccountWizard}=await server.ssrLoadModule('/src/AccountWizard.tsx'));
});
after(async()=>{await server?.close()});
const adapter={id:'org.folio.bybit.accounts',enabled:true,manifest:{name:'Bybit',capabilities:['api'],scopes:[]}};
const account={id:'a',platform_id:adapter.id,name:'合成主账户',partitions:['fund'],has_imports:true,last_synced_at:'2026-10-17T08:00:00Z'};
const c={id:'c',adapter_id:adapter.id,account_id:'a',partition_id:'holdings',partition_map:{fund:'fund'},kind:'api',verified:true,revision:'revision',schedule:{mode:'off',minutes:30},state:{last_success:account.last_synced_at},credentials:{api_key:true}};

test('only current protocol connections of active packages become tasks; legacy records remain historical',()=>{
 const current={...adapter,manifest:{...adapter.manifest,protocol_version:3,methods:{read:{label:'API'}},scopes:{fund:{label:'资金账户'}}}};
 const link={...c,protocol_version:3,method:'read',scopes:['fund']};
 const catalog={installed:[current,{id:'org.folio.usmart',enabled:true,manifest:{name:'盈立 SG'}}]};
 const retired={...link,task_removed:true};
 assert.deepEqual(adapterTasks([retired],catalog,[account]),[]);
 assert.match(connectionDisplayName(retired,current.manifest,account),/请重新配置/);
 const tasks=adapterTasks([link,{...link,id:'pending',verified:false,state:{}},c,{...c,id:'other',adapter_id:'org.folio.usmart'}],catalog,[account],[]);
 assert.deepEqual(tasks.map(j=>j.platformId),['org.folio.bybit.accounts']);
 assert.equal(tasks[0].platformName,'Bybit');
 assert.equal(tasks[0].name,'合成主账户 · API · 资金账户');
 assert.equal(tasks[0].state.last_success,account.last_synced_at);
 for(const status of [{enabled:false},{missing:true},{uninstalled:true}])assert.deepEqual(adapterTasks([link],{installed:[{...current,...status}]},[account]),[]);
 assert.deepEqual(adapterTasks([link],{installed:[]},[account]),[]);
});

test('account directory keeps manual and inactive platforms, with keyboard-accessible last sync time',()=>{
 const accounts=[account,{...account,id:'b',name:'第二账户'}, {id:'manual',platform_id:'manual',name:'手工账户',partitions:['holdings']}];
 assert.deepEqual(groupAccounts(accounts,[{id:adapter.id,name:'我的交易所'}]).map(g=>[g.name,g.accounts.length]),[['我的交易所',2],['manual',1]]);
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts,platforms:[],catalog:{installed:[]},connections:[c],onConfigure:()=>{}}));
 assert.match(html,/tabindex="0" title="最近成功同步：/);
 assert.match(html,/手工账户/);
 assert.match(html,/安装并启用对应适配包/);
 assert.doesNotMatch(html,/type="password"/);
});
test('account cards use host labels for physical partitions once without changing source account data',()=>{
 const id='dev.synthetic.wallet',item={id:'mapped',platform_id:id,name:'Synthetic wallet',
  partitions:['wallet','physical_wallet','custom_history'],partition_labels:{wallet:'来源钱包',physical_wallet:'来源钱包',custom_history:'<历史范围>'}};
 const declaration={id,enabled:true,manifest:{protocol_version:3,scopes:{wallet:{label:'旧范围名称'}}}};
 const before=structuredClone(item);
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[item],platforms:[{id,name:'Synthetic source'}],
  catalog:{installed:[declaration]},connections:[],onConfigure:()=>{}}));
 assert.match(html,/来源钱包 · &lt;历史范围&gt;/);
 assert.equal((html.match(/来源钱包/g)||[]).length,1);
 assert.doesNotMatch(html,/physical_wallet|旧范围名称|<历史范围>/);
 assert.deepEqual(item,before);
});
test('retained package labels remain readable without enabling configuration and unknown history stays visible',()=>{
 const id='dev.synthetic.retained',item={id:'retained',platform_id:id,name:'Retained',partitions:['shares','custom_history']};
 for(const status of [{enabled:false},{enabled:true,missing:true},{enabled:true,uninstalled:true}]){
  const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[item],platforms:[{id,name:'Synthetic source'}],
   catalog:{installed:[{id,...status,manifest:{protocol_version:3,scopes:{shares:{label:'保留证券'}}}}]},connections:[],onConfigure:()=>{}}));
  assert.match(html,/保留证券 · custom_history/);
  assert.match(html,/安装并启用对应适配包后可配置同步/);
  assert.doesNotMatch(html,/>配置账户</);
 }
});
test('task settings submit only editable fields and preserve optimistic revision',()=>{
 const body=connectionBody(c,{schedule:{mode:'interval',minutes:60}});
 assert.equal(body.expected_revision,'revision');
 assert.equal(body.schedule.minutes,60);
 assert.equal(body.credentials,undefined);
 assert.equal(body.verified,undefined);
 assert.equal(body.state,undefined);
});
const migrated={id:'primary',platform_id:'third.party',name:'配置账户',partitions:['shares']};
const migratedPackage={id:'third.party',enabled:false,manifest:{protocol_version:3,name:'第三方',scopes:{shares:{label:'已核对股份'}},methods:{read:{label:'本机读取'}}}};
test('new protocol task names distinguish multiple ranges of the same account and method',()=>{
 const adapter={...migratedPackage,enabled:true,manifest:{...migratedPackage.manifest,scopes:{shares:{label:'股份'},wallet:{label:'资金'}}}};
 const connections=['shares','wallet'].map(scope=>({id:scope,protocol_version:3,account_id:'primary',adapter_id:'third.party',
  method:'read',scopes:[scope],verified:true}));
 const tasks=adapterTasks(connections,{installed:[adapter]},[migrated]);
 assert.deepEqual(tasks.map(task=>task.name),['配置账户 · 本机读取 · 股份','配置账户 · 本机读取 · 资金']);
 assert.equal(tasks.length,2);
 assert.equal(connectionDisplayName(connections[0],adapter.manifest,migrated),tasks[0].name);
 assert.equal(connectionDisplayName(connections[0],undefined,undefined),'账户 · read · shares');
});

test('only empty accounts expose a drag grip and a non-clickable trash drop target',()=>{
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[account,{...account,id:'new',name:'Unused setup',has_imports:false,last_synced_at:null}],
  platforms:[],catalog:{installed:[]},connections:[],api:async()=>{},onConfigure:()=>{}}));
 assert.match(html,/拖动未导入账户 Unused setup 到垃圾桶/);assert.match(html,/未导入账户删除投放区/);
 assert.doesNotMatch(html,/<button[^>]*aria-label="(?:删除|拖动)未导入账户|>删除未导入账户</);
 assert.doesNotMatch(html,/拖动未导入账户 合成主账户/);
 assert.match(html,/删除前会核对并确认范围/);
});

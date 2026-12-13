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

test('split history shows each original partition destination without a configure action on the readonly parent',()=>{
 const id='third.party',parent={id:'parent',platform_id:id,name:'Original',partitions:['first','second'],has_imports:true,
  connector_migration_targets:[{account_id:'one',partitions:['first']},{account_id:'two',partitions:['second']}]};
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[parent,{id:'one',platform_id:id,name:'Family one',partitions:['holdings']},
  {id:'two',platform_id:id,name:'Family two',partitions:['holdings']}],platforms:[{id,name:'Source'}],
  catalog:{installed:[{id,enabled:true,manifest:{protocol_version:3}}]},connections:[],onConfigure:()=>{}}));
 assert.match(html,/first → Family one/);assert.match(html,/second → Family two/);
 assert.match(html,/原账户和分区历史保留/);assert.match(html,/请在迁移记录列出的配置账户同步/);
 assert.equal((html.match(/>配置账户</g)||[]).length,2);
});

test('archive-only source accounts and temporal destinations remain visible without active connections',()=>{
 const id='third.party',parent={id:'original',platform_id:id,name:'Original',partitions:['same'],
  connector_migration_targets:[{account_id:'earlier',partitions:['same'],history_only:true,reference_missing:true,
   first_as_of:'2026-09-01T00:00:00Z',last_as_of:'2026-09-03T00:00:00Z'}]};
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[parent,{id:'earlier',platform_id:id,name:'Earlier',partitions:['same'],
  connector_migration_history_only:true,connector_migration_unknown_history:true}],platforms:[{id,name:'Source'}],catalog:{installed:[]},connections:[],onConfigure:()=>{}}));
 assert.match(html,/same → Earlier/);assert.match(html,/仅保留旧来源历史，不恢复任务或计入当前持仓/);
 assert.match(html,/不代表该来源当前仍有这些持仓/);assert.match(html,/持仓时间/);
 assert.match(html,/原凭证引用未记录/);assert.match(html,/不是源站身份证明/);
});
test('only current protocol connections of active packages become tasks; legacy records remain historical',()=>{
 const current={...adapter,manifest:{...adapter.manifest,protocol_version:3,methods:{read:{label:'API'}},scopes:{fund:{label:'资金账户'}}}};
 const link={...c,protocol_version:3,method:'read',scopes:['fund']};
 const catalog={installed:[current,{id:'org.folio.usmart',enabled:true,manifest:{name:'盈立 SG'}}]};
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
test('legacy wizard explains the upgrade without collecting credentials or configuring a connection',()=>{
 const html=renderToStaticMarkup(createElement(AccountWizard,{adapter,api:async()=>{throw Error('Legacy entry must not load configuration')},onChange:()=>{},onClose:()=>{}}));
 assert.match(html,/需要升级/);
 assert.match(html,/原有持仓和历史仍可查看/);
 assert.match(html,/自动计划不会继续运行/);
 assert.doesNotMatch(html,/type="password"|aria-label="配置步骤"|新账户名称/);
});

const migrated={id:'primary',platform_id:'third.party',name:'配置账户',partitions:['shares'],connector_migration_task_history:[{
 connection:{id:'old',migration_source:'original-task',migration_account_id:'historical',method:'read',scopes:['shares'],
  pending_schedule:{mode:'daily',times:['09:00'],timezone:'Asia/Hong_Kong'}},last_success:'2026-10-17T08:00:00Z',legacy_partition_id:'original-shares'}]};
const historical={id:'historical',platform_id:'third.party',name:'<script>旧账户',partitions:['old'],connector_account_alias:'primary'};
const migratedPackage={id:'third.party',enabled:false,manifest:{protocol_version:3,name:'第三方',scopes:{shares:{label:'已核对股份'}},methods:{read:{label:'本机读取'}}}};
function migrationDirectory(accounts,connections=[]){return renderToStaticMarkup(createElement(AccountManager,
 {accounts,platforms:[{id:'third.party',name:'第三方平台'}],catalog:{installed:[migratedPackage]},connections,onConfigure:()=>{}}))}

test('account directory retains migration review history when the package is disabled',()=>{
 const html=migrationDirectory([migrated,historical]);
 assert.match(html,/<summary>迁移记录<\/summary>/);assert.match(html,/历史账户保留，当前同步在“配置账户”配置/);
 assert.match(html,/1 个未采用的旧任务配置仅留作历史，不会自动运行/);
 assert.match(html,/本机读取 · 已核对股份/);assert.match(html,/原计划：每天 09:00（Asia\/Hong_Kong）/);
 assert.match(html,/原分区：original-shares/);assert.match(html,/原账户：&lt;script&gt;旧账户/);
 assert.match(html,/最近成功：/);assert.doesNotMatch(html,/<script>|恢复计划|type="password"/);
});

test('migration relations never disclose a different platform with a colliding account ID',()=>{
 const html=migrationDirectory([migrated,{...historical,platform_id:'foreign',name:'FOREIGN ACCOUNT'}]);
 assert.match(html,/原账户：原配置账户/);assert.doesNotMatch(html,/历史账户保留，当前同步在“配置账户”配置/);
 assert.equal((html.match(/<summary>迁移记录<\/summary>/g)||[]).length,1);
});

test('retained migrated connections show new verification separately from the pending old schedule',()=>{
 const c={id:'retained',account_id:'primary',migration_source:'original',method:'read',scopes:['shares'],verified:false,
  pending_schedule:{mode:'interval',minutes:45,timezone:'Asia/Hong_Kong'}};
 const html=migrationDirectory([{...migrated,connector_migration_task_history:[]}],[c]);
 assert.match(html,/迁移后保留的连接/);assert.match(html,/尚需重新授权并核对/);assert.match(html,/原计划：每 45 分钟/);
 assert.doesNotMatch(html,/旧任务配置仅留作历史/);
 const verified=migrationDirectory([{...migrated,connector_migration_task_history:[]}],[{...c,verified:true,pending_schedule:undefined}]);
 assert.match(verified,/已完成新连接核对/);assert.doesNotMatch(verified,/原计划：/);
 const normal=migrationDirectory([{id:'normal',platform_id:'third.party',name:'新账户',partitions:['shares']}]);
 assert.doesNotMatch(normal,/<summary>迁移记录<\/summary>/);
});

test('new protocol task names distinguish multiple ranges of the same account and method',()=>{
 const adapter={...migratedPackage,enabled:true,manifest:{...migratedPackage.manifest,scopes:{shares:{label:'股份'},wallet:{label:'资金'}}}};
 const connections=['shares','wallet'].map(scope=>({id:scope,protocol_version:3,account_id:'primary',adapter_id:'third.party',
  method:'read',scopes:[scope],migration_source:'old',verified:false}));
 const tasks=adapterTasks(connections,{installed:[adapter]},[migrated]);
 assert.deepEqual(tasks.map(task=>task.name),['配置账户 · 本机读取 · 股份','配置账户 · 本机读取 · 资金']);
 assert.equal(tasks.length,2);
 assert.equal(connectionDisplayName(connections[0],adapter.manifest,migrated),tasks[0].name);
 assert.equal(connectionDisplayName(connections[0],undefined,undefined),'账户 · read · shares');
 assert.equal(connectionDisplayName({kind:'api'},undefined,{name:'旧账户'}),'旧账户 · API');
});

const globalHistory={id:'third.party',name:'第三方平台',connector_migration_task_history:[{
 connection:{id:'unassigned',migration_source:'<old-global>',migration_account_id:null,method:'read',scopes:['shares'],
  pending_schedule:{mode:'interval',minutes:50,timezone:'Asia/Hong_Kong'}},last_success:'2026-10-17T08:00:00Z'}]};
function globalDirectory(accounts){return renderToStaticMarkup(createElement(AccountManager,
 {accounts,platforms:[globalHistory],catalog:{installed:[migratedPackage]},connections:[],onConfigure:()=>{}}))}
test('unassigned global task history belongs to the platform and remains visible after all accounts are removed',()=>{
 const html=globalDirectory([]);
 assert.match(html,/<summary>平台迁移记录<\/summary>/);assert.match(html,/1 个旧全局任务未指定账户/);
 assert.match(html,/原账户：未指定/);assert.match(html,/原任务：&lt;old-global&gt;/);
 assert.match(html,/原计划：每 50 分钟/);assert.doesNotMatch(html,/<old-global>|恢复计划|type="password"/);
});
test('platform history is displayed once with its accounts and never creates a configuration action',()=>{
 const html=globalDirectory([migrated,historical]);
 assert.equal((html.match(/<summary>平台迁移记录<\/summary>/g)||[]).length,1);
 assert.match(html,/不会自动运行/);assert.doesNotMatch(html,/<button[^>]*>.*旧全局任务/);
});


test('legacy accounts remain visible with upgrade guidance instead of an executable setup button',()=>{
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[{id:'old',platform_id:'usmart',name:'Synthetic history',partitions:['holdings'],has_imports:true}],platforms:[],catalog:{installed:[{id:'org.folio.usmart',enabled:true,execution_retired:true,manifest:{name:'Legacy',protocol_version:1}}]},connections:[],onConfigure:()=>{}}));
 assert.match(html,/Synthetic history/);assert.match(html,/请升级适配包后重新授权并核对，原历史保留/);
 assert.doesNotMatch(html,/>配置账户</);
});

test('only empty accounts expose a drag grip and a non-clickable trash drop target',()=>{
 const html=renderToStaticMarkup(createElement(AccountManager,{accounts:[account,{...account,id:'new',name:'Unused setup',has_imports:false,last_synced_at:null}],
  platforms:[],catalog:{installed:[]},connections:[],api:async()=>{},onConfigure:()=>{}}));
 assert.match(html,/拖动未导入账户 Unused setup 到垃圾桶/);assert.match(html,/未导入账户删除投放区/);
 assert.doesNotMatch(html,/<button[^>]*aria-label="(?:删除|拖动)未导入账户|>删除未导入账户</);
 assert.doesNotMatch(html,/拖动未导入账户 合成主账户/);
 assert.match(html,/删除前会核对并确认范围/);
});

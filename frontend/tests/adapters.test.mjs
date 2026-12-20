import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server, AdapterPermissionTable, Adapters, ImportBatches, PolicyDetails, LegacyPolicyArchive, ScopeBindings, AdapterUpdateControl, ApiNetwork, ConnectionScopes, resolveScopeMap, ImportSource, PlatformManager, fileSelectionError, localDataText;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({AdapterPermissionTable,Adapters,AdapterUpdateControl}=await server.ssrLoadModule('/src/Adapters.tsx'));
 ({PolicyDetails,LegacyPolicyArchive}=await server.ssrLoadModule('/src/LegacyPolicyArchive.tsx'));
 ({ImportBatches,ScopeBindings,ConnectionScopes,resolveScopeMap}=await server.ssrLoadModule('/tests/fixtures/LegacyAdapterV2.tsx'));
 ({ApiNetwork}=await server.ssrLoadModule('/src/ApiNetwork.tsx'));
 ({ImportSource}=await server.ssrLoadModule('/src/ImportSource.tsx'));
 ({PlatformManager,localDataText}=await server.ssrLoadModule('/src/PlatformManager.tsx'));
 ({fileSelectionError}=await server.ssrLoadModule('/src/FileDropZone.tsx'));
});

test('quantity preview preserves unknown value, unmapped assets and atomic scope warning',()=>{
 const entry={snapshot:{partition_id:'fund',as_of:'2026-01-01',summary:{valuation:'quantity'},holdings:[{symbol:'<script>',market:'unmapped_bybit',name:'Synthetic',quantity:'2',value:null,cost:null}]},diff:{added:1,removed:0,changed:0}};
 const html=renderToStaticMarkup(createElement(ImportBatches,{preview:{batches:[entry,{...entry,snapshot:{...entry.snapshot,partition_id:'spot'}}]}}));
 assert.match(html,/未估值/);assert.match(html,/待映射 · 暂不查询行情/);assert.match(html,/同时提交以上 2 个分区/);assert.match(html,/&lt;script&gt;/);
 assert.doesNotMatch(html,/<script>/);
});

test('policy and scope selection make FUND-only coverage and publisher visible',()=>{
 const scope={id:'fund',label:'FUND 资金账户',description:'不含 UNIFIED 和 Earn'};
 const html=renderToStaticMarkup(createElement(PolicyDetails,{record:{publisher:'publisher-fingerprint',digest:'digest',policy:{id:'test',version:'1.0.0',origin:'https://api.bybit.com',auth:{kind:'bybit_v5_hmac'},scopes:{fund:scope},operations:{},identity:{}}}}));
 assert.match(html,/不含 UNIFIED 和 Earn/);assert.match(html,/publisher-fingerprint/);assert.match(html,/完整预检响应不交给解析器/);
 const selection=renderToStaticMarkup(createElement(ScopeBindings,{scopes:[scope],partitions:['fund'],value:{fund:'fund'},onChange:()=>{}}));
 assert.match(selection,/一起保存/);assert.match(selection,/绑定 FUND 资金账户/);
});
after(async()=>{await server?.close()});

test('permissions show full document scope, host boundary and retention with escaped author text',()=>{
 const html=renderToStaticMarkup(createElement(AdapterPermissionTable,{permissions:[
  {data:'document_text',reader:'parser',purpose:'<img src=https://evil.example onerror=alert(1)>',recipient:'仅本机',required:true,retention:'不保存全文'},
  {data:'api_credentials',reader:'host',purpose:'受核验认证',recipient:'https://broker.example',required:true,retention:'本机加密保存'}
 ]}));
 assert.match(html,/所选文档全文（可能含姓名、账号）/);
 assert.match(html,/仅主程序/);
 assert.match(html,/本机解析器/);
 assert.match(html,/不保存全文/);
 assert.match(html,/&lt;img/);
 assert.doesNotMatch(html,/<img|<script|<iframe/);
});

test('new-user adapter page keeps imports uncommitted and explains first review',()=>{
 const html=renderToStaticMarkup(createElement(Adapters,{api:async()=>{},onChange:()=>{}}));
 assert.match(html,/尚未安装券商平台/);
 assert.match(html,/手动录入与场外现金仍可使用/);
 assert.match(html,/API 可直接查询预览，核对后开启计划/);
 assert.doesNotMatch(html,/确认完整持仓并保存|已启用/);
});

test('adapter and policy importers start as dialog buttons without inline forms',()=>{
 for(const accept of ['.folio-adapter','.folio-policy,.json']){
  const html=renderToStaticMarkup(createElement(ImportSource,{label:'导入',fileLabel:'选择文件',urlLabel:'文件地址',accept,busy:false,onFile:async()=>{},onUrl:async()=>{},onReady:()=>{}}));
  assert.match(html,/<button[^>]*aria-haspopup="dialog"/);assert.match(html,/>导入<\/button>/);
  assert.doesNotMatch(html,/<details|<summary|<dialog|<input|<form/);
 }
});

test('drag and picker files enforce single-file type and size before inspection',()=>{
 const file=(name,size=1)=>({name,size});
 for(const accept of ['.folio-adapter','.folio-policy,.json']){
  assert.match(fileSelectionError([],accept,1024),/一次选择一个/);
  assert.match(fileSelectionError([file('a'),file('b')],accept,1024),/多个文件/);
  assert.match(fileSelectionError([file('private.pdf')],accept,1024),/类型不符/);
  assert.match(fileSelectionError([file('empty'+accept.split(',')[0],0)],accept,1024),/为空/);
  assert.match(fileSelectionError([file('large'+accept.split(',')[0],1025)],accept,1024),/过大/);
  assert.equal(fileSelectionError([file('valid'+accept.split(',')[0].toUpperCase(),1024)],accept,1024),'');
 }
 assert.equal(fileSelectionError([file('policy.json')],'.folio-policy,.json',1024),'');
 assert.equal(localDataText({has_data:false}),'本地无数据');
 assert.notEqual(localDataText(undefined),'本地无数据');
});

test('platform cards merge bundled and installed packages and keep retained data manageable',()=>{
 const manifest={name:'Synthetic',version:'1.0.0',author:'Example',capabilities:[]};
 const data={has_data:true,accounts:1,connections:0,credentials:0,imports:2,holdings:3,history:0};
 const installed={id:'org.folio.binance',manifest,official:true,enabled:true,versions:[],local_data:data};
 const retained={id:'dev.example.other',manifest,local_data:data};
 const empty={id:'dev.empty',manifest,local_data:{...data,has_data:false}};
 const html=renderToStaticMarkup(createElement(PlatformManager,{catalog:{bundled:[{id:installed.id,manifest}],installed:[installed],retained:[retained,empty]},api:async()=>{},busy:false,error:'',work:async()=>{},onConfigure:()=>{},onPreview:()=>{},onCleared:async()=>{},focus:null,onFocused:()=>{},message:'',permissions:()=>null,updateControl:()=>null}));
 assert.equal((html.match(/data-adapter-id=/g)||[]).length,2);
 assert.match(html,/官方适配包/);assert.match(html,/第三方适配包/);assert.match(html,/本地存在 1 个账户、2 条导入记录 数据/);
 assert.match(html,/>管理数据</);assert.match(html,/>配置账户</);assert.match(html,/>卸载</);
 assert.doesNotMatch(html,/已安装适配包|保留的本地数据|清除本平台本地数据|dev.empty/);
});

test('update controls explain local scope and disable packages without an update source',()=>{
 const render=(channel)=>renderToStaticMarkup(createElement(AdapterUpdateControl,{adapter:{id:'dev.example',manifest:{},update_channel:channel},busy:false,onCheck:()=>{}}));
 const manual=render('manual');assert.match(manual,/<button[^>]*disabled/);assert.match(manual,/导入新版文件/);assert.doesNotMatch(manual,/检查更新/);
 const bundled=render('bundled');assert.match(bundled,/检查随附版本/);assert.match(bundled,/仅检查本机/);assert.doesNotMatch(bundled,/<button[^>]*disabled/);
 const online=render('online');assert.match(online,/检查更新/);assert.doesNotMatch(online,/<button[^>]*disabled/);
});

test('shared network settings disclose proxy route and DNS recipient without requiring Binance',()=>{
 const html=renderToStaticMarkup(createElement(ApiNetwork,{api:async()=>{},onChange:()=>{},status:{mode:'system',proxy_url:'',route:'http://127.0.0.1:10808',error:''}}));
 assert.match(html,/API 与行情网络连接/);assert.match(html,/API 适配包和公开行情/);assert.doesNotMatch(html,/Bybit|币安/);assert.match(html,/127\.0\.0\.1:10808/);
 assert.match(html,/Cloudflare（1\.1\.1\.1）/);assert.match(html,/仅发送域名，不发送密钥、请求路径或持仓/);
 assert.match(html,/仍校验公网 IP 和服务证书/);
});


test('selectable scopes default to fund, respect deselection and never invent expanded consent',()=>{
 const scopes=[{id:'fund'},{id:'unified'},{id:'earn_flexible'},{id:'earn_onchain'}], partitions=scopes.map(s=>s.id);
 assert.deepEqual(resolveScopeMap(scopes,partitions,{},true,'holdings'),{fund:'fund'});
 assert.deepEqual(resolveScopeMap(scopes,partitions,{fund:'',earn_flexible:'earn_flexible'},true,'holdings'),{earn_flexible:'earn_flexible'});
 assert.deepEqual(resolveScopeMap(scopes,partitions,{fund:''},true,'holdings'),{});
 assert.deepEqual(resolveScopeMap(scopes,partitions,{},false,'holdings'),Object.fromEntries(partitions.map(s=>[s,s])));
});

test('existing connection scope editor preserves saved scope and explains first review and stale holdings',()=>{
 const html=renderToStaticMarkup(createElement(ConnectionScopes,{connection:{partition_map:{fund:'fund'}},adapter:{manifest:{selectable_scopes:true,scopes:['fund','earn_flexible']},policy_info:{scopes:{fund:{label:'FUND'},earn_flexible:{label:'活期理财（本金）',description:'需 Earn 读取权限，不含待分配收益'}}}},partitions:['fund','earn_flexible'],busy:false,onSave:()=>{}}));
 assert.equal((html.match(/checked=""/g)||[]).length,1);
 assert.match(html,/保存同步范围/);assert.match(html,/沿用已存凭证/);assert.match(html,/重新查询预览/);assert.match(html,/已有持仓继续保留/);assert.match(html,/不含待分配收益/);
});

test('scope warnings survive preview and are escaped as data',()=>{
 const html=renderToStaticMarkup(createElement(ImportBatches,{preview:{snapshot:{partition_id:'earn_onchain',as_of:'2026-01-01',warnings:['仅非 LST 本金 <script>'],holdings:[]},diff:{added:0,removed:0,changed:0}}}));
 assert.match(html,/仅非 LST 本金 &lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
});


test('rollback to the old required FUND package still offers a repairable scope editor',()=>{
 const html=renderToStaticMarkup(createElement(ConnectionScopes,{connection:{partition_map:{fund:'fund',earn_flexible:'earn_flexible'}},adapter:{manifest:{scopes:['fund']},policy_info:{scopes:{fund:{label:'FUND'}}}},partitions:['fund','earn_flexible'],busy:false,onSave:()=>{}}));
 assert.match(html,/当前版本不支持原连接的部分范围/);assert.match(html,/保存同步范围/);assert.doesNotMatch(html,/<button[^>]*disabled|type="checkbox"/);
});


test('retired platform cards keep data management without setup, enable, rollback or old updates',()=>{
 const record={id:'dev.example.old',execution_retired:true,enabled:false,missing:false,
  manifest:{name:'Synthetic old platform',version:'1.0.0',author:'Example',protocol_version:2,capabilities:['api']},
  active:'one',versions:[{digest:'one',version:'1.0.0'},{digest:'two',version:'1.1.0'}]};
 const html=renderToStaticMarkup(createElement(PlatformManager,{catalog:{bundled:[],installed:[record],retained:[]},api:async()=>{},busy:false,error:'',work:async()=>{},onConfigure:()=>{},onPreview:()=>{},onCleared:async()=>{},focus:null,onFocused:()=>{},message:'',permissions:()=>null,updateControl:p=>createElement(AdapterUpdateControl,{adapter:p,busy:false,onCheck:()=>{}})}));
 assert.match(html,/需要升级/);assert.match(html,/旧版连接已停用/);assert.match(html,/持仓和历史可继续查看/);
 assert.match(html,/>管理数据</);assert.match(html,/>卸载</);assert.match(html,/>导出包</);
 assert.doesNotMatch(html,/>配置账户<|>重新启用<|>查看并安装<|回退到已安装版本|>检查更新</);
});

test('legacy policy archive shows signed history and export without new policy imports',()=>{
 const record={publisher:'synthetic-publisher',digest:'synthetic-digest',policy:{id:'dev.example.old-policy',version:'1.0.0',origin:'https://broker.example',auth:{kind:'none'},operations:{}}};
 assert.equal(renderToStaticMarkup(createElement(LegacyPolicyArchive,{records:[]})),'');
 const html=renderToStaticMarkup(createElement(LegacyPolicyArchive,{records:[record]}));
 assert.match(html,/旧版接口策略记录/);assert.match(html,/synthetic-publisher/);assert.match(html,/导出历史策略/);
 assert.match(html,/无需另装接口策略/);
 assert.doesNotMatch(html,/导入策略|确认保存策略|type="file"|type="password"/);
});

test('retired official package can review an available current bundle while old execution stays unavailable',()=>{
 const record={id:'org.folio.usmart',execution_retired:true,bundled_upgrade:true,enabled:true,missing:false,
  manifest:{name:'Synthetic history',version:'1.0.0',author:'Example',protocol_version:1,capabilities:[]},
  active:'old',versions:[{digest:'old',version:'1.0.0'}]};
 const html=renderToStaticMarkup(createElement(PlatformManager,{catalog:{bundled:[{...record,execution_retired:false}],installed:[record],retained:[]},api:async()=>{},busy:false,error:'',work:async()=>{},onConfigure:()=>{},onPreview:()=>{},onCleared:async()=>{},focus:null,onFocused:()=>{},message:'',permissions:()=>null,updateControl:p=>createElement(AdapterUpdateControl,{adapter:p,busy:false,onCheck:()=>{}})}));
 assert.match(html,/检查随附新版/);assert.match(html,/核对迁移和访问范围后才安装/);
 assert.match(html,/持仓和历史可继续查看/);assert.doesNotMatch(html,/>配置账户<|>重新启用<|回退到已安装版本/);
});

test('discovered bundled versions are actionable inside the package update control',()=>{
 const adapter={id:'org.folio.binance',official:true,update_channel:'bundled',manifest:{update_url:''}};
 const html=renderToStaticMarkup(createElement(AdapterUpdateControl,{adapter,busy:false,onCheck:()=>{},
  releases:[{digest:'synthetic-version',version:'2.4.0'}],onReview:()=>{}}));
 assert.match(html,/检查随附版本/);assert.match(html,/仅检查本机随附版本/);
 assert.match(html,/发现新版 2.4.0/);assert.match(html,/aria-label="检查更新版本 2.4.0"/);
 assert.doesNotMatch(html,/disabled|type="password"/);
});

test('retained software compatibility is explicitly historical and does not describe active built-in readers',async()=>{
 const {SoftwareCompatibility}=await server.ssrLoadModule('/src/SoftwareCompatibility.tsx');
 const html=renderToStaticMarkup(createElement(SoftwareCompatibility,{value:{historical:true,software:'Synthetic desktop',
  environment:'Synthetic Windows',required_for:'Old reader',verified_versions:[{version:'1.0',scope:'Historical cash',verification:'Old evidence'}],
  version_note:'Historical record',setup:'Old setup',independent_methods:'Old file import'}}));
 assert.match(html,/旧版软件兼容记录/);assert.match(html,/Historical cash/);assert.match(html,/当前版本不再运行它/);
 assert.match(html,/新版适配包声明的软件要求与访问范围/);assert.doesNotMatch(html,/读取组件随主程序更新/);
});

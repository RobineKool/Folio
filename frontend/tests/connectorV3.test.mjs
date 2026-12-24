import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,adapterTasks,defaults,configIssue,fileAccept,credentialFields,scopeIssue,AccountWizard,ConnectorPermissions,ConnectorPreview,manifest;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({adapterTasks}=await server.ssrLoadModule('/src/adapterAccounts.ts'));
 ({defaults,configIssue,fileAccept,credentialFields,scopeIssue}=await server.ssrLoadModule('/src/connectorConfig.ts'));
 ({AccountWizard}=await server.ssrLoadModule('/src/AccountWizard.tsx'));
 ({ConnectorPermissions}=await server.ssrLoadModule('/src/ConnectorPermissions.tsx'));
 ({ConnectorPreview}=await server.ssrLoadModule('/src/ConnectorPreview.tsx'));
 manifest=JSON.parse(await readFile('../backend/connector_v3/examples/statement/manifest.json','utf8'));
 for(const method of Object.values(manifest.methods))method.config??={};
});
after(async()=>{await server?.close()});

test('pooled activity scopes require all related wallets while ordinary balances remain selectable',()=>{
 const method={proof:{activity:{scopes:['spot','funding','earn']}}};
 assert.match(scopeIssue(method,['spot']),/同时选择全部关联范围/);
 assert.equal(scopeIssue(method,['earn','funding','spot']),'');
 assert.equal(scopeIssue(method,['stocks']),'');
 assert.equal(scopeIssue({},['spot']),'');
});

test('Binance wallet and stock permissions omit retired history requests',async()=>{
 const m=JSON.parse(await readFile('../backend/connector_v3/packages/binance/manifest.json','utf8'));
 assert.deepEqual(Object.keys(m.methods).sort(),['api','stock_history']);
 for(const method of Object.keys(m.methods)){
  const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method,scopes:m.methods[method].scopes}));
  assert.doesNotMatch(html,/myTrades|tradeFlow|capital\/withdraw\/history|首次成本须单独确认/);
 }
});

test('activity preview distinguishes unknown fees, missing amounts and unavailable trade pairs from complete empty history',()=>{
 const snapshot={partition_id:'pool',as_of:'2026-01-01T00:00:00Z',holdings:[],summary:{totals:{},pooled_activity:{
  window:{start:1767139200000,end:1767225600000},events:[{kind:'buy',amount:null,fees:null},{kind:'reward',amount:null,fees:[]}],
  sources:[{queries:{unavailable:[{asset:'<img src=x>'},{asset:'TEST'}]}}]}}};
 const render=()=>renderToStaticMarkup(createElement(ConnectorPreview,{manifest:{scopes:{pool:{label:'Pooled wallet'}}},preview:{account_name:'Synthetic',snapshots:[snapshot]}}));
 const html=render();assert.match(html,/已读取并核对 2 条活动/);assert.match(html,/1 条活动的费用未知/);assert.match(html,/1 条成交的结算金额未知/);
 assert.match(html,/不能将查询缺口当作没有成交/);assert.match(html,/保存持仓不会替你确认本金/);assert.match(html,/&lt;img src=x&gt;/);assert.doesNotMatch(html,/<img/);
 snapshot.summary.pooled_activity.events=[];snapshot.summary.pooled_activity.sources=[];
 const empty=render();assert.match(empty,/已读取并核对 0 条活动/);assert.doesNotMatch(empty,/费用未知|结算金额未知|缺少对应交易对/);
});

test('activity permissions disclose lookback, pooled scopes and known versus unknown fees',()=>{
 const m=structuredClone(manifest);m.scopes={pool:{label:'Pooled wallet'},other:{label:'Other'}};
 m.operations=Object.fromEntries(['trades','rewards','unknown'].map(id=>[id,{capability:'http.request',purpose:`Read ${id} <img src=x>`,spec:{origin:'https://broker.example',path:'/'+id}}]));
 m.methods={api:{scopes:['pool','other'],operations:Object.keys(m.operations),proof:{kind:'http_portfolio',identity_operation:'identity',
  scopes:{pool:{evidence:Object.keys(m.operations)},other:{evidence:[]}},activity:{scopes:['pool'],lookback_days:89,sources:[
   {operation:'trades',namespace:'trades',fees:[{asset:'fee_asset',quantity:'fee'}]},
   {operation:'rewards',namespace:'rewards',fees:[]},{operation:'unknown',namespace:'unknown',fees:null}]}}}};
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method:'api',scopes}));
 const html=render(['pool']);assert.match(html,/流水与费用核对/);assert.match(html,/最近 89 天/);assert.match(html,/Pooled wallet/);
 assert.match(html,/逐页检查并重复读取/);assert.match(html,/不补为零/);assert.match(html,/不会替你确认成本基线/);
 assert.match(html,/核对来源费用/);assert.match(html,/发布者声明此类活动无费用/);assert.match(html,/费用未知/);
 assert.match(html,/&lt;img src=x&gt;/);assert.doesNotMatch(html,/<img/);
 assert.doesNotMatch(render(['other']),/流水与费用核对|Read trades/);
});

test('accrual permissions explain exact counter growth only for selected evidence',()=>{
 const m=structuredClone(manifest);m.operations={};m.scopes={earn:{label:'Earn'},wallet:{label:'Wallet'}};
 m.methods={api:{scopes:['earn','wallet'],operations:[],proof:{kind:'http_portfolio',scopes:{earn:{evidence:['growing']},wallet:{evidence:[]}},operations:{
  growing:{accruals:[{quantity:'amount',counter:'<img src=x>'}]}}}}};
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method:'api',scopes}));
 const html=render(['earn']);assert.match(html,/累计收益与持仓增长核对/);assert.match(html,/增量必须精确相等/);
 assert.match(html,/数量或计数器减少/);assert.match(html,/此规则不推算成本/);assert.match(html,/amount 的增长/);
 assert.match(html,/&lt;img src=x&gt;/);assert.doesNotMatch(html,/<img/);
 assert.doesNotMatch(render(['wallet']),/累计收益与持仓增长核对|amount/);
});

test('instrument rules disclose exact precedence, source scope and bounded prefix transformation',()=>{
 const m=structuredClone(manifest);m.operations={};m.scopes={fund:{label:'Mixed wallet'},other:{label:'Other wallet'}};
 m.methods={api:{scopes:['fund','other'],operations:[],proof:{kind:'http_portfolio',identity_operation:'identity',scopes:{
  fund:{evidence:[],instruments:{USDC:{market:'crypto',category:'stablecoin'},'<img src=x>':{symbol:'SAFE',market:'custom',category:'other'}},instrument_prefixes:[
   {prefix:'SHR:',strip_prefix:true,market:'us_stock',category:'stock',currency:'USD',first_characters:'ABC',characters:'ABC123.-',min_length:1,max_length:15}]},
  other:{evidence:[]}}}}};
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method:'api',scopes}));
 const html=render(['fund']);assert.match(html,/标的识别：Mixed wallet/);assert.match(html,/优先匹配/);
 assert.match(html,/USDC → USDC · 稳定币/);assert.match(html,/真实股票 · 美股 · USD/);
 assert.match(html,/SHR:/);assert.match(html,/移除前缀/);assert.match(html,/1–15/);assert.match(html,/不会换算数量/);
 assert.match(html,/&lt;img src=x&gt;/);assert.doesNotMatch(html,/<img/);
 assert.doesNotMatch(render(['other']),/标的识别|SHR:|SAFE/);
});

test('mixed preview distinguishes stock and crypto tickers and retains original source codes and quantities',()=>{
 const snapshot={partition_id:'holdings',as_of:'2026-01-01T00:00:00Z',summary:{totals:{},instrument_mapping:{sources:{
  'us_stock:AAPL':{symbol:'SHR:AAPL',quantity:'1.25',mapped:true},'crypto:AAPL':{symbol:'AAPL',quantity:'10',mapped:true},
  'unmapped:ODD':{symbol:'ODD',quantity:'0.123456789012345',mapped:false}}}},holdings:[
   {market:'us_stock',symbol:'AAPL',name:'AAPL',category:'stock',currency:'USD',quantity:'1.25'},
   {market:'crypto',symbol:'AAPL',name:'AAPL',category:'crypto',currency:'USD',quantity:'10'},
   {market:'unmapped',symbol:'ODD',name:'ODD',category:'other',currency:'USD',quantity:'0.123456789012345'}]};
 const html=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:{account_name:'Synthetic',identity_kind:'stable',snapshots:[snapshot]}}));
 assert.match(html,/真实股票 · 美股 · USD/);assert.match(html,/加密资产 · 加密市场 · USD/);
 assert.match(html,/来源代码：SHR:AAPL · 原始数量：1\.25/);assert.match(html,/0\.123456789012345/);
 assert.match(html,/未匹配标的映射，保留来源代码待核对/);
});

test('signed receipt relationships disclose selected symbols, units and freshness limits',()=>{
 const m=structuredClone(manifest);m.scopes.wallet={label:'Receipt wallet',description:'Shares',kind:'quantity',representations:[
  {market:'receipt',symbol:'R-X',target_scope:'assets',target_market:'crypto',target_symbol:'X',group:'flexible',label:'Flexible balance',max_age_seconds:3600}]};
 m.scopes.assets={label:'Asset wallet',description:'Assets',kind:'quantity'};
 m.methods.file.scopes=['wallet','assets'];
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method:'file',scopes:['wallet']}));
 assert.match(html,/R-X → X/);assert.match(html,/Flexible balance/);assert.match(html,/指定分项余额/);
 assert.match(html,/同一账户、连接和凭证代次/);assert.match(html,/允许相差 1 小时/);assert.match(html,/份额与余额不要求相等/);
 const other=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method:'file',scopes:['assets']}));
 assert.doesNotMatch(other,/R-X|凭证对账/);
});
test('API credential fields and permissions are scoped to the selected method',async()=>{
 const api=JSON.parse(await readFile('../backend/connector_v3/packages/bybit/manifest.json','utf8'));
 assert.deepEqual(credentialFields(api,'api').sort(),['api_key','api_secret']);
 assert.deepEqual(credentialFields(manifest,'file'),[]);
 const scoped=structuredClone(api);
 scoped.operations.fund.spec.auth.key='custody_only';
 assert.ok(credentialFields(scoped,'api',['fund']).includes('custody_only'));
 assert.ok(!credentialFields(scoped,'api',['unified']).includes('custody_only'));
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:api,method:'api'}));
 assert.match(html,/https:\/\/api.bybit.com\/v5\/user\/query-api/);
 assert.match(html,/hmac_sha256/);assert.match(html,/不跟随重定向/);
 assert.doesNotMatch(html,/SYNTHETIC-SECRET|SYNTHETIC-KEY/);
 const fund=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:api,method:'api',scopes:['fund']}));
 assert.match(fund,/query-account-coins-balance/);assert.doesNotMatch(fund,/\/v5\/earn\/position|\/v5\/position\/list/);
});
test('new package declarations drive wizard, labels and method-scoped permissions',()=>{
 const adapter={id:manifest.id,enabled:true,manifest};
 const html=renderToStaticMarkup(createElement(AccountWizard,{adapter,api:async()=>[],onChange:()=>{},onClose:()=>{}}));
 assert.match(html,/选择账户/);assert.match(html,/账户名称（必填）/);assert.doesNotMatch(html,/创建自动更新连接/);
 const p=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'mail'}));
 assert.match(p,/statements@broker.example/);assert.match(p,/Synthetic statement/);assert.match(p,/只读收件箱/);
 const file=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'file'}));
 assert.doesNotMatch(file,/只读收件箱/);
 assert.equal(fileAccept(manifest,'file'),'.json,.txt');
 const c={id:'c',protocol_version:3,adapter_id:adapter.id,account_id:'a',method:'file',kind:'file',verified:true,schedule:{mode:'off'}};
 const tasks=adapterTasks([c],{installed:[adapter]},[{id:'a',name:'测试账户'}]);
 assert.equal(tasks[0].name,'测试账户 · 文件导入');assert.equal(tasks[0].id,'connector:c');assert.equal(tasks[0].platformId,manifest.id);
});

test('HTTP object-name access is explained only for selected operations, including row metadata',async()=>{
 const api=JSON.parse(await readFile('../backend/connector_v3/packages/bybit/manifest.json','utf8'));
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:api,method:'api',scopes}));
 assert.doesNotMatch(render(['fund']),/字段名称列表/);
 api.operations.identity.spec.fields.shape={path:'$',kind:'keys'};
 assert.match(render(['fund']),/字段名称列表/);assert.match(render(['fund']),/不包含对应字段的值/);
 delete api.operations.identity.spec.fields.shape;
 api.operations.earn_flexible.spec.rows.items.fields.shape={path:'$',kind:'keys'};
 assert.doesNotMatch(render(['fund']),/字段名称列表/);
 assert.match(render(['earn_flexible']),/字段名称列表/);
});

test('public clock consent gives the exact unsigned endpoint only for selected operations',async()=>{
 const api=JSON.parse(await readFile('../backend/connector_v3/packages/bybit/manifest.json','utf8'));
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:api,method:'api',scopes}));
 assert.doesNotMatch(render(['fund']),/校准服务时间/);
 api.operations.earn_flexible.spec.auth.external_clock={path:'/synthetic/time',server_time:'serverTime',status:400,error:'code',equals:-1021};
 assert.doesNotMatch(render(['fund']),/synthetic\/time|校准服务时间/);
 const html=render(['earn_flexible']);
 assert.match(html,/GET https:\/\/api.bybit.com\/synthetic\/time/);
 assert.match(html,/此请求不携带 API 凭证/);assert.match(html,/最多重新校准并重试一次/);
 assert.doesNotMatch(html,/SYNTHETIC-SECRET|SYNTHETIC-KEY/);
});

test('composed quantity consent includes every selected source and hides unrelated scopes',async()=>{
 const api=JSON.parse(await readFile('../backend/connector_v3/packages/bybit/manifest.json','utf8'));
 api.required_host_capabilities.push('http.quantity_sources.v1');
 const scope=api.methods.api.proof.scopes.fund;
 for(const field of ['operation','symbol','quantity','unique','catalog'])delete scope[field];
 scope.sources=[{operation:'fund',symbol:'coin',quantities:['quantity']},{operation:'earn_flexible',symbol:'coin',quantities:['quantity']}];
 scope.aggregate=true;scope.evidence=['fund','earn_flexible'];
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:api,method:'api',scopes}));
 const html=render(['fund']);
 assert.match(html,/query-account-coins-balance/);assert.match(html,/\/v5\/earn\/position/);
 assert.doesNotMatch(html,/\/v5\/position\/list|\/v5\/earn\/product/);
 assert.doesNotMatch(render(['unified']),/query-account-coins-balance|\/v5\/earn\/position/);
});
test('declarative required and optional fields preserve false and integer boundaries',()=>{
 const fields={required:{label:'编号',type:'string',required:true,max_length:5},optional:{type:'boolean',default:false},count:{label:'页数',type:'integer',minimum:1,maximum:4}};
 assert.deepEqual(defaults(fields),{optional:false});
 assert.match(configIssue(fields,{}),/必填/);
 assert.equal(configIssue(fields,{required:'abcd',count:4}),'');
 assert.match(configIssue(fields,{required:'abcd',count:4.5}),/整数/);
 assert.match(configIssue(fields,{required:'abcd',count:0}),/整数/);
});

test('previously successful tasks remain visible until rechecked',()=>{
 const adapter={id:manifest.id,enabled:true,manifest};
 const c={id:'migrated',protocol_version:3,adapter_id:adapter.id,account_id:'a',method:'file',kind:'file',verified:false,schedule:{mode:'off'}};
 const connections=[{...c,migration_source:'legacy'}, {...c,id:'updated',state:{last_success:'2026-01-01T00:00:00Z'}}, {...c,id:'new'}];
 const tasks=adapterTasks(connections,{installed:[adapter]},[{id:'a',name:'合成账户'}]);
 assert.deepEqual(tasks.map(t=>t.id),['connector:updated']);
 assert.ok(tasks.every(t=>!t.configured&&t.platformId===manifest.id));
 for(const status of [{enabled:false},{missing:true},{uninstalled:true}])
  assert.deepEqual(adapterTasks(connections,{installed:[{...adapter,...status}]},[]),[]);
 assert.equal(adapterTasks([{...c,verified:true}],{installed:[adapter]},[])[0].configured,true);
});

test('task shortcuts require authorization before preview or schedule restoration',async()=>{
 const {connectionStartStep}=await server.ssrLoadModule('/src/connectorConfig.ts');
 const c={kind:'desktop',authorized:false,verified:false};
 for(const requested of [3,4])assert.equal(connectionStartStep(c,requested),2);
 assert.equal(connectionStartStep({...c,authorized:true},3),3);
 assert.equal(connectionStartStep({...c,authorized:true},4),3);
 assert.equal(connectionStartStep({...c,authorized:true,verified:true},4),4);
 assert.equal(connectionStartStep({...c,authorized:true},2),2);
 assert.equal(connectionStartStep({...c,authorized:true,kind:'file'},3),2);
 assert.equal(connectionStartStep(c,0),0);
 assert.equal(connectionStartStep(null,3),0);
});

test('finishing a manual-only source preserves its pending plan; restoration keeps the full original schedule',async()=>{
 const {completionSchedule}=await server.ssrLoadModule('/src/connectorConfig.ts');
 const c={schedule:{mode:'off'},pending_schedule:{mode:'daily',minutes:75,times:['09:20','18:40'],timezone:'Asia/Shanghai',catch_up:false}};
 const before=structuredClone(c);
 for(const frequency of ['off','30'])for(const restore of [false,true])assert.equal(completionSchedule(c,false,restore,frequency),null);
 assert.deepEqual(c,before);
 assert.deepEqual(completionSchedule(c,true,true,'off'),before.pending_schedule);
 assert.deepEqual(completionSchedule(c,true,false,'60'),{mode:'interval',minutes:60,times:['09:00'],timezone:'Asia/Hong_Kong',catch_up:true});
 assert.equal(completionSchedule(c,true,false,'off').mode,'off');
 // An expired session can disable the picker while a saved schedule is active.
 // Finishing must still turn that schedule off instead of silently retaining it.
 assert.equal(completionSchedule({...c,schedule:{mode:'daily'}},false,true,'60').mode,'off');
});

test('new failed previews stay out of tasks and duplicate matching respects account, method and scopes',async()=>{
 const {matchingConnections}=await server.ssrLoadModule('/src/connectorConfig.ts');
 const adapter={id:manifest.id,enabled:true,manifest};
 const c={id:'new',protocol_version:3,adapter_id:adapter.id,account_id:'a',method:'file',scopes:['holdings'],verified:false,state:{status:'error',last_attempt:'2026-01-01T00:00:00Z'}};
 assert.deepEqual(adapterTasks([c],{installed:[adapter]},[]),[]);
 assert.deepEqual(matchingConnections([c],adapter.id,'a','file',['holdings']),[c]);
 for(const [account,method,scopes] of [['b','file',['holdings']],['a','mail',['holdings']],['a','file',['cash']]])
  assert.deepEqual(matchingConnections([c],adapter.id,account,method,scopes),[]);
 const {disconnectPath}=await server.ssrLoadModule('/src/adapterAccounts.ts');
 assert.equal(disconnectPath(c),'/connectors/connections/new/disconnect');
 assert.throws(()=>disconnectPath({...c,protocol_version:2}),/协议 3/);
});

test('mail permission confirmation shows host-bound user filters and bounded header inspection',()=>{
 const m=structuredClone(manifest);m.operations.mailbox.spec.sender_field='sender';m.operations.mailbox.spec.subject_field='topic';
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:m,method:'mail',config:{sender:'forwarder@example.test',topic:'转发日结单'}}));
 assert.match(html,/forwarder@example.test/);assert.match(html,/转发日结单/);assert.match(html,/200/);
 assert.doesNotMatch(html,/statements@broker.example/);
});
test('preview exposes liabilities, exact amounts, unknown quantities and removals before consent',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:{account_name:'测试账户',identity_kind:'weak',
  previous:[{partition_id:'holdings',holdings:[{market:'',symbol:'OLD',name:'旧资产',currency:'CNY'}]}],
  snapshots:[{partition_id:'holdings',as_of:'2026-01-01T00:00:00Z',summary:{totals:{CNY:'123.4500000001'}},liabilities:{CNY:'12.34'},
   holdings:[{market:'',symbol:'NEW',name:'新资产',currency:'CNY',quantity:null,price:null,value:'123.4500000001',cost:null}]}]}}));
 assert.match(html,/弱身份/);assert.match(html,/旧资产 \(OLD\)/);assert.match(html,/CNY 12.34/);
 assert.match(html,/123\.4500000001/);assert.match(html,/来源单价/);assert.match(html,/来源成本/);
 assert.equal((html.match(/<td>未知<\/td>/g)||[]).length,3);
});

test('weak account display hint is escaped for manual review and never reused for stable identity',()=>{
 const preview={account_name:'合成本地账户',identity_kind:'weak',identity_hint:'合成<img src=x onerror=bad()>昵称',snapshots:[]};
 const render=value=>renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:value}));
 const html=render(preview);
 assert.match(html,/来源显示名/);assert.match(html,/请核对对应的本地账户/);
 assert.match(html,/合成&lt;img src=x onerror=bad\(\)&gt;昵称/);assert.doesNotMatch(html,/<img/);
 assert.doesNotMatch(render({...preview,identity_kind:'stable'}),/来源显示名|onerror/);
 assert.doesNotMatch(render({...preview,identity_hint:undefined}),/来源显示名/);
});

test('preview explains source valuation and shows original return labels without inventing unknowns',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:{account_name:'合成账户',identity_kind:'stable',
  snapshots:[{partition_id:'holdings',as_of:'2026-01-01T00:00:00Z',warnings:['按显示精度记录。'],summary:{valuation:'source',totals:{USD:'40'},
   reported_returns:{':SYNTH':{daily_label:'昨日收益',daily:null,cumulative_label:'持仓盈亏',cumulative:'-4.000',percent:'-9.09'}}},
   holdings:[{symbol:'SYNTH',name:'合成股票',currency:'USD',quantity:'0.4',value:'40',cost:'44'}]}]}}));
 assert.match(html,/独立行情不会重估/);assert.match(html,/按显示精度记录/);
 assert.match(html,/昨日收益/);assert.match(html,/-4\.000/);assert.match(html,/-9\.09%/);
 assert.match(html,/<td>未知<small>昨日收益/);
});

test('desktop consent names the target and actions without claiming unverified compatibility',async()=>{
 const desktop=JSON.parse(await readFile('../backend/connector_v3/packages/usmart/manifest.json','utf8'));
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:desktop,method:'desktop_cash'}));
 assert.match(html,/uSMART Trade/);assert.match(html,/usmart trade.exe/);
 assert.match(html,/另需授权的桌面操作/);assert.match(html,/切换页面：交易/);assert.match(html,/操作控件：资产总览/);
 assert.match(html,/自动任务不会抢占前台/);assert.match(html,/发布者声明已验证：v4\.6\.12/);
 assert.match(html,/显示缩放 150%/);assert.match(html,/显示缩放 125%/);
 for(const software of desktop.software) assert.ok(html.includes(software.note));
 assert.match(html,/自动成本的支持范围以包内规则为准/);
 assert.match(html,/不代表主程序独立认证/);assert.doesNotMatch(html,/操作控件：刷新/);
 assert.equal((html.match(/读取目标软件/g)||[]).length,1);
});

test('browser preview preserves page return totals and wholly unknown fund return labels',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:{account_name:'合成网页账户',identity_kind:'weak',
  snapshots:[{partition_id:'holdings',as_of:'2026-01-01T00:00:00Z',summary:{valuation:'source',totals:{CNY:'125.00'},
   reported_totals:{currency:'CNY',daily_label:'页头昨日收益',daily:null,cumulative_label:'页头累计收益',cumulative:'-1.50'},
   reported_returns:{':000001':{unavailable:true,daily_label:'万份收益',daily:null,cumulative_label:'累计收益',cumulative:null}}},
   holdings:[{symbol:'000001',name:'合成基金',currency:'CNY',value:'125.00'}]}]}}));
 assert.match(html,/来源页头收益（CNY）/);assert.match(html,/页头昨日收益：未知/);assert.match(html,/页头累计收益：-1\.50/);
 assert.match(html,/来源收益不用于反推份额、净值或成本/);assert.match(html,/<td>未知<small>万份收益/);
 assert.match(html,/<td>未知<small>累计收益/);assert.doesNotMatch(html,/unavailable|NaN|undefined/);
});

test('historical statements explain cost evidence without claiming current holdings will be removed',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:{account_name:'合成账户',identity_kind:'stable',
  previous:[{partition_id:'holdings',holdings:[{market:'',symbol:'NEW',name:'最新资产',currency:'USD'}]}],
  snapshots:[{partition_id:'holdings',as_of:'2026-01-01T00:00:00Z',historical:true,
   summary:{totals:{USD:'10'},statement_activity:{complete:false,reason:'缺少逐项费用。'}},
   holdings:[{symbol:'OLD',name:'历史资产',currency:'USD',quantity:'1',value:'10'}]}]}}));
 assert.match(html,/<details>/);assert.match(html,/历史结单/);assert.match(html,/不会覆盖日期更新的当前持仓/);
 assert.match(html,/自动成本待核对/);assert.match(html,/缺少逐项费用/);assert.doesNotMatch(html,/将从当前持仓移除/);
});

test('account configuration follows the exact signed platform id',async()=>{
 const {AccountManager}=await server.ssrLoadModule('/src/AccountManager.tsx');
 const id='org.folio.usmart';
 const catalog={installed:[{id,enabled:true,manifest:{protocol_version:3,scopes:{desktop_us_equities:{label:'美股及碎股'}}}}]};
 const html=renderToStaticMarkup(createElement(AccountManager,{catalog,platforms:[{id,name:'合成券商'}],
  accounts:[{id:'synthetic',platform_id:id,name:'合成账户',partitions:['desktop_us_equities'],has_imports:true,last_synced_at:'2026-02-01T00:00:00Z'}],
  connections:[],onConfigure:()=>{}}));
 assert.match(html,/美股及碎股/);assert.match(html,/配置账户/);
 assert.doesNotMatch(html,/安装并启用对应适配包后可配置同步/);assert.doesNotMatch(html,/尚未成功同步/);
});

test('one-minute API/mail schedules and foreground desktop manual-only restoration',async()=>{
 const {automaticSource,completionSchedule}=await server.ssrLoadModule('/src/connectorConfig.ts');
 for(const kind of ['api','mail']){
  assert.equal(automaticSource(kind),true);
  assert.equal(completionSchedule({kind,schedule:{mode:'off'}},true,false,'1').minutes,1);
 }
 const desktop={kind:'desktop',schedule:{mode:'off'},pending_schedule:{mode:'interval',minutes:30}};
 assert.equal(automaticSource('desktop'),false);
 assert.equal(completionSchedule(desktop,true,true,'1'),null);
 assert.equal(completionSchedule({...desktop,schedule:{mode:'daily'}},true,true,'1').mode,'off');
});

test('quote sources and account scopes reflect extensible market metadata and disabled package state',async()=>{
 const {QuoteSources}=await server.ssrLoadModule('/src/QuoteSources.tsx');
 const {AccountScopes}=await server.ssrLoadModule('/src/AccountScopes.tsx');
 const marketHtml=renderToStaticMarkup(createElement(QuoteSources,{
  status:{
   paused_sources:['hk_stock'],
   markets:{hk_stock:{id:'hk_stock',label:'港股行情',kind:'security',currency:'HKD'}},
   sources:{hk_stock:[{id:'hk-feed',name:'模拟港股源'}]},
   selected:{hk_stock:'off'},
  },
  config:{sources:{hk_stock:'off'}},
  onChange:()=>{},
 }));
 assert.match(marketHtml,/港股行情/);
 assert.match(marketHtml,/模拟港股源/);
 assert.match(marketHtml,/港股行情的来源已变更或不可用/);
 const scopeHtml=renderToStaticMarkup(createElement(AccountScopes,{
  account:{name:'停用账户',partitions:['fund'],scope_status:[
   {id:'fund',label:'资金账户',selected:true,enabled:false,authorized:false,verified:false,executable:false,overlaps:[]},
  ]},
 }));
 assert.match(scopeHtml,/已选 · 适配包未启用/);
 assert.doesNotMatch(scopeHtml,/已授权/);
});

test('cost carry confirmation keeps host checkbox fixed and renders adapter note as supplementary text',async()=>{
 const {CostCarryConfirm}=await server.ssrLoadModule('/src/CostAutomation.tsx');
 const {CarryDialogBody}=await server.ssrLoadModule('/src/abyss/pages/analysis/Analysis.tsx');
 const sample={
  holding_id:'h1',snapshot_id:'s2',previous_snapshot_id:'s1',
  symbol:'000001',name:'合成标的',quantity:'100',cost:'120.00',currency:'CNY',
  previous_as_of:'2026-01-01T00:00:00Z',provider:'合成来源',account:'测试账户',
  confirmation_note:'请额外核对<img src=x>来源说明',
 };
 const classic=renderToStaticMarkup(createElement(CostCarryConfirm,{
  action:sample,checked:false,busy:false,onToggle:()=>{},onCancel:()=>{},onConfirm:()=>{},
 }));
 assert.match(classic,/我确认两份来源记录之间没有影响持仓成本的业务变化。/);
 assert.match(classic,/来源补充说明：请额外核对&lt;img src=x&gt;来源说明/);
 assert.doesNotMatch(classic,/<img/);
 const abyss=renderToStaticMarkup(createElement(CarryDialogBody,{
  value:sample,checked:false,busy:false,onToggle:()=>{},
 }));
 assert.match(abyss,/我确认两份来源记录之间没有影响持仓成本的业务变化。/);
 assert.match(abyss,/来源补充说明：请额外核对&lt;img src=x&gt;来源说明/);
 assert.doesNotMatch(abyss,/<img/);
});

test('cleared mail credentials pause readiness across adapterTasks, classic JobCard, abyss AbyssTaskCard, scopes and wizard',async()=>{
 const {taskReadiness}=await server.ssrLoadModule('/src/adapterAccounts.ts');
 const {connectionStartStep}=await server.ssrLoadModule('/src/connectorConfig.ts');
 const {JobCard}=await server.ssrLoadModule('/src/Connections.tsx');
 const {AbyssTaskCard}=await server.ssrLoadModule('/src/abyss/pages/sync/Sync.tsx');
 const {AccountScopes}=await server.ssrLoadModule('/src/AccountScopes.tsx');
 const adapter={id:manifest.id,enabled:true,manifest};
 const conn={
  id:'mail-1',protocol_version:3,adapter_id:adapter.id,account_id:'a',method:'mail',kind:'mail',
  scopes:['holdings'],authorized:true,verified:true,ready:false,executable:false,
  runtime_state:{installed:true,enabled:true,authorized:true,ready:false,verified:true,executable:false,reason:'missing_mail_credentials'},
  schedule:{mode:'interval',minutes:30,times:['09:00'],timezone:'Asia/Shanghai',catch_up:true},
  state:{status:'success',last_success:'2026-01-01T00:00:00Z',next_run:'2020-01-01T00:00:00Z',message:'上次同步成功'},
 };
 assert.equal(taskReadiness(conn).ready,false);
 assert.equal(taskReadiness(conn).badge,'需重新授权');
 assert.equal(connectionStartStep(conn,3),2);
 assert.equal(connectionStartStep(conn,4),2);

 const [job]=adapterTasks([conn],{installed:[adapter]},[{id:'a',name:'邮件测试账户'}]);
 assert.equal(job.configured,false);
 assert.equal(job.ready,false);
 assert.equal(job.readinessReason,'missing_mail_credentials');
 assert.equal(job.adapterConnection.verified,true);
 assert.equal(job.state.last_success,'2026-01-01T00:00:00Z');

 const classicHtml=renderToStaticMarkup(createElement(JobCard,{job,onSync:()=>{},onSettings:()=>{},onConnect:()=>{}}));
 assert.match(classicHtml,/需重新授权/);
 assert.match(classicHtml,/已暂停（缺少邮箱授权）/);
 assert.match(classicHtml,/检查邮箱授权/);
 assert.doesNotMatch(classicHtml,/已就绪|同步成功|2020/);

 const abyssHtml=renderToStaticMarkup(createElement(AbyssTaskCard,{job,running:false,onOpenSettings:()=>{},onSync:()=>{}}));
 assert.match(abyssHtml,/需重新授权/);
 assert.match(abyssHtml,/已暂停（缺少邮箱授权）/);
 assert.match(abyssHtml,/检查邮箱授权/);
 assert.doesNotMatch(abyssHtml,/已就绪|2020/);

 const scopeHtml=renderToStaticMarkup(createElement(AccountScopes,{
  account:{name:'邮件测试账户',partitions:['holdings'],scope_status:[
   {id:'holdings',label:'持仓',selected:true,enabled:true,authorized:true,ready:false,verified:true,executable:false,overlaps:[]},
  ]},
 }));
 assert.match(scopeHtml,/已核验 · 待恢复就绪/);
 assert.doesNotMatch(scopeHtml,/class="scope-ok"/);
});

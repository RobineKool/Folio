import {before,after,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {readFileSync} from 'node:fs';
let server,baselinePayload,ConnectorBaseline,ConnectorPermissions,PositionPermissions,ConnectorPreview;
const definition={scope:'stocks',label:'Opening stock positions',market:'us_stock',currency:'USD',categories:['stock','etf'],max_age_days:366,max_holdings:1000};
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({baselinePayload,ConnectorBaseline}=await server.ssrLoadModule('/src/ConnectorBaseline.tsx'));
 ({ConnectorPermissions}=await server.ssrLoadModule('/src/ConnectorPermissions.tsx'));
 ({PositionPermissions}=await server.ssrLoadModule('/src/PositionPermissions.tsx'));
 ({ConnectorPreview}=await server.ssrLoadModule('/src/ConnectorPreview.tsx'));
});
after(async()=>{await server?.close()});

test('baseline input keeps exact decimal strings and unknown cost',()=>{
 const quantity='0.12345678901234567890123456789012345';
 const body=baselinePayload(definition,{revision:'connection-revision'},'baseline-revision','2026-01-01T00:00:00Z',[
  {symbol:' AAPL ',name:'',category:'stock',quantity,cost:''},
  {symbol:'SPY',name:'SYNTHETIC ETF',category:'etf',quantity:'1.0000000000000000000001',cost:'0'},
 ],false,true);
 assert.equal(body.holdings[0].quantity,quantity);assert.equal(body.holdings[0].cost,null);
 assert.equal(body.holdings[1].cost,'0');assert.equal(body.holdings[1].quantity,'1.0000000000000000000001');
 assert.equal(body.holdings[0].symbol,'AAPL');assert.equal(body.holdings[0].market,'us_stock');
 assert.equal(body.connection_revision,'connection-revision');assert.equal(body.expected_revision,'baseline-revision');
 assert.equal(body.complete,true);
});

test('empty basis and complete confirmation must be explicit',()=>{
 const row={symbol:'AAPL',name:'',category:'stock',quantity:'',cost:''};
 assert.throws(()=>baselinePayload(definition,{revision:'r'},null,'2026-01-01T00:00:00Z',[row],false,true),/代码与数量/);
 assert.throws(()=>baselinePayload(definition,{revision:'r'},null,'2026-01-01T00:00:00Z',[row],true,false),/全部持仓/);
 assert.deepEqual(baselinePayload(definition,{revision:'r'},null,'2026-01-01T00:00:00Z',[row],true,true).holdings,[]);
 assert.throws(()=>baselinePayload(definition,{revision:'r'},null,'invalid date',[],true,true),/准确的基线时间/);
});

test('baseline form explains local confirmation, unknown cost, CSV draft and paused plans',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorBaseline,{definition,connection:{id:'c',revision:'r'},api:async()=>({}),busy:false,onChange:async()=>{},onReady:()=>{},onBusy:()=>{}}));
 assert.match(html,/Opening stock positions/);assert.match(html,/基线由你提供/);assert.match(html,/完整持仓基线/);
 assert.match(html,/剩余总成本未知请留空/);assert.match(html,/CSV 草稿/);assert.match(html,/空基线/);
 assert.match(html,/此基线包含该时点本范围的全部持仓/);assert.match(html,/已入账持仓和基线历史保留/);
 assert.match(html,/step="1"/);assert.doesNotMatch(html,/checked=""/);
});

test('local baseline access is disclosed only for the selected authorized scope',()=>{
 const manifest={scopes:{stocks:{label:'Stocks'},wallet:{label:'Wallet'}},operations:{opening:{capability:'portfolio.baseline.read',purpose:'Read confirmed local basis',spec:{scope:'stocks'}}},
  methods:{api:{kind:'api',scopes:['stocks','wallet'],operations:['opening'],baseline:definition,proof:{kind:'http_portfolio',identity_operation:'identity',scopes:{stocks:{evidence:[]},wallet:{evidence:[]}}}}}};
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'api',scopes}));
 const html=render(['stocks']);assert.match(html,/Read confirmed local basis/);assert.match(html,/适配包不能创建或替你确认/);
 assert.match(html,/不是服务商资产证明/);assert.doesNotMatch(render(['wallet']),/Read confirmed local basis|完整持仓基线/);
});

test('position reconstruction discloses history windows and user cost provenance only for its scope',()=>{
 const manifest={scopes:{stocks:{label:'Stocks'},wallet:{label:'Wallet'}},methods:{api:{proof:{operations:{fills:{windows:{seconds:604800}}},
  scopes:{stocks:{positions:{operation:'fills'}},wallet:{}}}}}};
 const html=renderToStaticMarkup(createElement(PositionPermissions,{manifest,method:'api',scopes:['stocks']}));
 assert.match(html,/最长 7 天/);assert.match(html,/逐页核对并重复读取/);assert.match(html,/最新修订/);
 assert.match(html,/剩余成本显示未知/);assert.match(html,/拆股、转入转出/);
 assert.equal(renderToStaticMarkup(createElement(PositionPermissions,{manifest,method:'api',scopes:['wallet']})),'');
 const preview={account_name:'SYNTHETIC',snapshots:[{partition_id:'stocks',as_of:'2026-01-15T00:00:00Z',holdings:[],
  summary:{connector_scope:'stocks',totals:{},position_reconstruction:{baseline_as_of:'2026-01-01T00:00:00Z',through:1768435200000}}}]};
 const content=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview}));
 assert.match(content,/剩余成本（基线）/);assert.match(content,/其余已知成本来自你确认的基线/);
});

test('Binance selected stock scope discloses host quotes and wallet-only does not widen access',()=>{
 const manifest=JSON.parse(readFileSync(new URL('../../backend/connector_v3/packages/binance/manifest.json',import.meta.url),'utf8'));
 const render=scopes=>renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'api',scopes}));
 const html=render(['stocks']);assert.doesNotMatch(html,/equity\/trade\/history/);assert.match(html,/equity\/market\/quote/);
 const advanced=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'stock_history',scopes:['stocks']}));
 assert.match(advanced,/equity\/trade\/history/);assert.match(advanced,/从基线重建持仓/);
 assert.match(html,/开启“同步时获取来源报价”/);assert.match(html,/本机才会按已核验的股票代码/);assert.match(html,/公开行情由其他开关控制/);assert.match(html,/不发送数量或成本/);assert.match(html,/报价失败仍保留数量/);
 assert.doesNotMatch(render(['spot']),/equity\/trade\/history|equity\/market\/quote|读取你在此账户与连接中确认/);
 const snapshot={partition_id:'stocks',as_of:'2026-01-15T00:00:00Z',holdings:[{market:'us_stock',symbol:'AAPL',name:'Synthetic',currency:'USD',quantity:'2',price:'101',value:'202',price_as_of:'2026-01-15T00:01:00Z'}],
  summary:{connector_scope:'stocks',totals:{},position_quotes:{prices:{'us_stock:AAPL':{price:'101'}}}}};
 const preview=renderToStaticMarkup(createElement(ConnectorPreview,{manifest,preview:{account_name:'SYNTHETIC',snapshots:[snapshot]}}));
 assert.match(preview,/买卖中价/);assert.match(preview,/读取于/);assert.match(preview,/101/);assert.match(preview,/202/);
});

import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server,ConnectorPermissions,QuoteApprovalDialog,manifest;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({ConnectorPermissions}=await server.ssrLoadModule('/src/ConnectorPermissions.tsx'));
 ({QuoteApprovalDialog}=await server.ssrLoadModule('/src/QuoteApprovalDialog.tsx'));
 manifest=JSON.parse(await readFile('../backend/connector_v3/packages/binance/manifest.json','utf8'));
});
after(async()=>{await server?.close()});

test('receipt consent describes a bounded generic code relationship using package labels without hardcoded flexible wording',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'api',scopes:['spot','earn']}));
 assert.match(html,/LD\{代码\} → \{代码\}/);assert.match(html,/不限于固定标的名单/);
 assert.match(html,/对应 Simple Earn 活期/);assert.match(html,/缺少对应余额或代码有歧义/);
 assert.doesNotMatch(html,/活期分项|对应活期余额|凭证对账：LDBTC|凭证对账：LDUSDT/);
 const custom=structuredClone(manifest);
 custom.scopes.spot.representations=[];
 custom.scopes.spot.representation_prefixes=[{market:'synthetic_receipt',prefix:'ST-',target_scope:'earn',target_market:'crypto',group:'staking',label:'质押本金分项',min_suffix:2,max_suffix:10,max_age_seconds:3600,suffix_characters:'ABCDEFGHIJKLMNOPQRSTUVWXYZ-',exclude_symbols:['ST-EXEMPT']}];
 const customHtml=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest:custom,method:'api',scopes:['spot','earn']}));
 const prefixSection=customHtml.slice(customHtml.indexOf('凭证对账：ST-'));
 assert.match(prefixSection,/ST-\{代码\} → \{代码\}/);
 assert.match(prefixSection,/质押本金分项/);
 assert.match(prefixSection,/声明字符集/);
 assert.match(prefixSection,/例外代码：ST-EXEMPT/);
 assert.doesNotMatch(prefixSection,/活期/);
});

test('ordinary wallet stocks have no baseline form while the separate advanced method retains reconstruction',()=>{
 assert.equal(manifest.methods.api.baseline,undefined);
 assert.ok(manifest.methods.stock_history.baseline);
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'api',scopes:['funding','stocks']}));
 assert.match(html,/本范围不含：美股/);assert.match(html,/本范围仅同步：美股/);
 assert.match(html,/数量独立核验后/);assert.doesNotMatch(html,/从基线重建持仓/);
});

test('public quote consent identifies local tickers, its data limits, cancellation and optional partial refresh',()=>{
 const html=renderToStaticMarkup(createElement(QuoteApprovalDialog,{data:{revision:'0'.repeat(64),items:[{id:'1'.repeat(32),symbol:'MSFT',account:'Synthetic stocks'}]},api:async()=>({}),onClose:()=>{},onUpdate:()=>{}}));
 assert.match(html,/MSFT · Synthetic stocks/);assert.match(html,/取消/);assert.match(html,/仅更新已授权标的/);
 assert.match(html,/授权所选并更新价格/);assert.match(html,/至少 60 个有效日收益/);
 assert.match(html,/不发送账户名称、数量、成本或 API 凭证/);
});

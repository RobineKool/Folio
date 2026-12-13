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

test('receipt consent describes a bounded generic currency relationship instead of a hardcoded coin list',()=>{
 const html=renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method:'api',scopes:['spot','earn']}));
 assert.match(html,/LD\{币种\} → \{币种\}/);assert.match(html,/不限于固定币种名单/);
 assert.match(html,/活期分项/);assert.match(html,/缺少对应余额或代码有歧义/);
 assert.doesNotMatch(html,/凭证对账：LDBTC|凭证对账：LDUSDT/);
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

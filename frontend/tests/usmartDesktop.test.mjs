import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server, DesktopPreview, ProfitDisplay, ValuationModal;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({DesktopPreview}=await server.ssrLoadModule('/tests/fixtures/LegacyDesktopPreview.tsx'));
 ({ProfitDisplay}=await server.ssrLoadModule('/src/ProfitDisplay.tsx'));
 ({ValuationModal}=await server.ssrLoadModule('/src/PortfolioTools.tsx'));
});
after(async()=>{await server?.close()});
const r={provider:'盈立 SG',unit_cost:'110.000',cumulative:'-4.000',cumulative_label:'持仓盈亏',percent:'-9.09',daily:'0.10',daily_label:'今日盈亏'};
const row={symbol:'SYNTH',name:'合成股票',currency:'USD',quantity:'0.4',value:'40',original_value:'40',cost:'44',cost_source:'imported',reported_returns:r,method:'connector',timestamp_kind:'retrieved',valuation_kind:'source',price_source:'盈立 SG 桌面市值',as_of:'2026-01-01T00:00:00Z',unrealized:'-4',unrealized_percent:'-9.09',pnl_amount:'-4',pnl_source:'platform',pnl_currency:'USD',pnl_rate_estimated:false};
test('desktop preview shows shares, actual unit cost, P&L amount and platform percentage',()=>{
 const preview={identity_hint:'合成账户',has_statement:true,snapshot:{holdings:[row],as_of:row.as_of,summary:{total:'40',reported_returns:{SYNTH:r}}}};
 const html=renderToStaticMarkup(createElement(DesktopPreview,{preview,account:'合成账户'}));
 for(const text of ['0.4','110.000','40.00','-4.00','-9.09','美元现金由独立现金任务或最近结单提供','手动盈亏和成本优先']) assert.ok(html.includes(text),text);
 const fresh=renderToStaticMarkup(createElement(DesktopPreview,{preview:{...preview,has_statement:false},account:'新账户'}));
 assert.match(fresh,/未导入的资产仍未知/);assert.match(fresh,/不代表账户总资产/);
});
test('profit display identifies the desktop provider without a reference-rate label',()=>{
 const html=renderToStaticMarkup(createElement(ProfitDisplay,{row,base:'USD'}));
 assert.match(html,/盈立 SG同步/);assert.match(html,/-4.00/);assert.match(html,/-9.09/);
 assert.doesNotMatch(html,/理财通同步|参考收益率/);
 const manual=renderToStaticMarkup(createElement(ProfitDisplay,{row:{...row,pnl_source:'manual',pnl_amount:'2'},base:'USD'}));
 assert.match(manual,/手动 · 同步保留/);
});
test('cash preview separates USD cash from stocks and explains replacement including zero',()=>{
 const cash={available:'20.25',frozen:'5.25',total:'25.50',withdrawable:'18.00',source:'交易 → 美股资产 → 资产总览（美元）'};
 const preview={identity_hint:'合成账户',has_statement:true,snapshot:{holdings:[row,{symbol:'CASH.USD',category:'cash',value:'25.50'}],as_of:row.as_of,summary:{total:'65.50',stock_total:'40',cash,reported_returns:{SYNTH:r}}}};
 const html=renderToStaticMarkup(createElement(DesktopPreview,{preview,account:'合成账户'}));
 for(const text of ['1 项美股','20.25','5.25','25.50','可用现金','冻结资金','替换同账户结单中的美元现金','即使现金为零','其他币种现金与负债继续']) assert.ok(html.includes(text),text);
 assert.doesNotMatch(html,/2 项美股|NaN|18.00/);
 const fresh=renderToStaticMarkup(createElement(DesktopPreview,{preview:{...preview,has_statement:false},account:'新账户'}));
 assert.match(fresh,/其他币种现金与负债未知/);
});
test('valuation details retain USD and read time for desktop returns',()=>{
 const html=renderToStaticMarkup(createElement(ValuationModal,{row,onClose:()=>{}}));
 assert.match(html,/读取时间/);assert.match(html,/平台原始金额/);
 assert.doesNotMatch(html,/ CNY/);
});
test('cash-only task preview has no stock table or instruction to confirm stock coverage',()=>{
 const cash={available:'20.25',frozen:'5.25',total:'25.50',source:'交易 → 美股资产 → 资产总览（美元）'};
 const preview={identity_hint:'合成账户',has_statement:true,snapshot:{holdings:[{symbol:'CASH.USD',category:'cash',value:'25.50'}],as_of:row.as_of,summary:{coverage:'usd_cash',total:'25.50',stock_total:'0',cash,reported_returns:{}}}};
 const html=renderToStaticMarkup(createElement(DesktopPreview,{preview,account:'合成账户'}));
 for(const text of ['仅更新美元现金','美股持仓不变','20.25','5.25','25.50'])assert.ok(html.includes(text),text);
 assert.doesNotMatch(html,/购买均价|0 项美股|同时核对普通美股|preview-table|NaN/);
});

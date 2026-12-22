import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {toggleTagFilter} from '../src/portfolioFilters.ts';

let server, HoldingsSection, AssetIcon, ReceiptReconciliation, BookmarkTags, GroupOptions, AllocationLegend;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({HoldingsSection}=await server.ssrLoadModule('/src/HoldingsSection.tsx'));
 ({AssetIcon}=await server.ssrLoadModule('/src/AssetIcon.tsx'));
 ({ReceiptReconciliation}=await server.ssrLoadModule('/src/ReceiptReconciliation.tsx'));
 ({BookmarkTags}=await server.ssrLoadModule('/src/CustomTags.tsx'));
 ({GroupOptions}=await server.ssrLoadModule('/src/GroupOptions.tsx'));
 ({AllocationLegend}=await server.ssrLoadModule('/src/ProfitDisplay.tsx'));
});
after(async()=>{await server?.close()});
const row={id:'test',symbol:'BTC',name:'Bitcoin',icon:'btc',source:'manual',category:'crypto',risk:'high',currency:'USD',quantity:'2',value:'120',base_value:'120',cost:'100',unrealized:'20',unrealized_percent:'20',weight:'10',as_of:'2026-09-25T00:00:00Z',valuation_kind:'quote',cost_source:'manual'};
const render=(changes={})=>renderToStaticMarkup(createElement(HoldingsSection,{rows:[{...row,...changes}],base:'USD',caption:'Test',names:{manual:'测试账户'},categories:{crypto:'加密资产',cash:'现金'},risks:{high:'高风险'},onProfit:()=>{},onEdit:()=>{},onValue:()=>{},onExport:()=>{}}));

test('web values preserve unknown quantity and identify the date as retrieval time',()=>{
 const html=render({method:'connector',timestamp_kind:'retrieved',valuation_kind:'source',quantity:null,cost:null,unrealized:null,unrealized_percent:null});
 assert.match(html,/持有数量<\/span><strong>未知/);
 assert.match(html,/读取于/);
 assert.match(html,/已核对来源金额/);
 assert.doesNotMatch(html,/NaN|持仓截至/);
});

test('receipt audit starts collapsed, preserves both units, and has no cost editor',()=>{
 const receipt={...row,symbol:'LDBTC',account:'Test account',quantity:'0.00321098',excluded:true,
  exclusion_reason:'representation_receipt',hidden_by_default:true,
  receipt_match:{symbol:'BTC',matched_quantity:'0.00325678',as_of:row.as_of}};
 const html=renderToStaticMarkup(createElement(ReceiptReconciliation,{rows:[receipt,{...row,symbol:'LDUNKNOWN'}]}));
 assert.match(html,/<details class="panel receipt-ledger">/);
 assert.doesNotMatch(html,/<details[^>]+open|LDUNKNOWN|补充成本|<button|<input/);
 assert.match(html,/0\.00321098/);
 assert.match(html,/0\.00325678 BTC/);
 assert.match(html,/已排除重复统计/);
 assert.equal(renderToStaticMarkup(createElement(ReceiptReconciliation,{rows:[row]})),'');
});

test('third party receipt labels and source-specific time rules have no fixed platform wording',()=>{
 const receipt={...row,symbol:'R-BTC',account:'Synthetic',quantity:'2',excluded:true,exclusion_reason:'representation_receipt',
  receipt_match:{symbol:'BTC',matched_quantity:'0.3',total_quantity:'1',provider:'Independent custodian',label:'Flexible pool',source_label:'Receipt ledger',max_age_seconds:3600,as_of:row.as_of}};
 const html=renderToStaticMarkup(createElement(ReceiptReconciliation,{rows:[receipt]}));
 assert.match(html,/Independent custodian · Flexible pool/);assert.match(html,/Receipt ledger：/);
 assert.match(html,/允许相差 1 小时/);assert.match(html,/0\.3 BTC/);assert.match(html,/不能直接相加/);
 assert.doesNotMatch(html,/币安|Earn|现货|LD|<button|<input/);
});

test('brand artwork renders actual vector paths instead of fragile URL masks',()=>{
 for(const icon of ['btc','eth','bnb','usdt','tsla','nvda','nflx','meta','googl','avgo','mcd','aapl']){
  const html=renderToStaticMarkup(createElement(AssetIcon,{asset:{...row,icon}}));
  assert.match(html,/<svg[^>]+viewBox="0 0 24 24"/);
  assert.match(html,/<path[^>]+d="[Mm]/);
  assert.doesNotMatch(html,/mask-image|data:image/);
 }
});
test('cards show signed gain and loss, currency, and estimated valuation label',()=>{
 const profit=render();
 assert.match(profit,/\+20\.00/);
 assert.match(profit,/\+20\.00%/);
 assert.match(profit,/unified-profit positive/);
 const loss=render({unrealized:'-20',unrealized_percent:'-20',valuation_kind:'estimate'});
 assert.match(loss,/-20\.00%/);
 assert.match(loss,/unified-profit negative/);
 assert.match(loss,/按成本计算 · 估算/);
});

const reported={daily_label:'昨日浮动盈亏(元)',daily:'0.00',cumulative_label:'累计浮动盈亏(元)',cumulative:'64.25'};
test('one unified profit in both layouts keeps currency, rate and edit action',()=>{
 const previous=globalThis.localStorage;
 try{
  for(const view of ['cards','table']){
   Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:()=>view}});
   const changes={source:'custom.dev.funds',method:'connector',quantity:null,currency:'CNY',cost:null,unrealized:'11.26',unrealized_percent:'2.56',reported_returns:{...reported,provider:'合成来源'},pnl_amount:'64.25',pnl_currency:'CNY',pnl_source:'platform',pnl_rate_estimated:true};
   const html=render(changes);
   assert.match(html,/持仓盈亏/);
   assert.match(html,/\+64\.25 <small>CNY/);
   assert.match(html,/参考收益率 \+2\.56%/);
   assert.match(html,/合成来源同步/);
   assert.match(html,/修改盈亏 BTC/);
   assert.doesNotMatch(html,/平台累计浮动盈亏|独立列示|\+64\.25%|\+64\.25 <small>USD|NaN/);
   assert.match(render({...changes,pnl_amount:'-12.34'}),/unified-profit negative/);
   assert.doesNotMatch(render({...changes,excluded:true}),/64\.25/);
   assert.doesNotMatch(render({...changes,hidden_by_default:true}),/64\.25/);
   assert.match(render({...changes,pnl_source:'manual',pnl_needs_review:true}),/手动 · 同步保留/);
  }
 }finally{Object.defineProperty(globalThis,'localStorage',{configurable:true,value:previous})}
});

test('allocation legend toggles compact profit amounts and weighted rates without changing allocation',()=>{
 const groups=[{key:'stocks',label:'股票',value:350,rows:[{...row,base_value:'120',unrealized:'20',pnl_basis:'100'},{...row,id:'2',base_value:'230',unrealized:'30',pnl_basis:'200'}]}];
 const props={groups,total:350,base:'USD',colors:['blue'],selection:null,onSelect:()=>{}};
 const hidden=renderToStaticMarkup(createElement(AllocationLegend,{...props,showProfit:false}));
 const shown=renderToStaticMarkup(createElement(AllocationLegend,{...props,showProfit:true}));
 for(const html of [hidden,shown]){assert.match(html,/350.00/);assert.match(html,/100.0%/)}
 assert.doesNotMatch(hidden,/allocation-profit|收益率/);
 assert.match(shown,/\+50.00/);assert.match(shown,/\+16.67%/);
 const partial=renderToStaticMarkup(createElement(AllocationLegend,{...props,showProfit:true,groups:[{...groups[0],rows:[groups[0].rows[0],{...row,unrealized:null}]}]}));
 assert.match(partial,/已知 1 \/ 2 项/);
});

test('pooled crypto cost preserves original USDT denomination and its evidence',()=>{
 const html=render({cost_source:'connector_pool',cost_currency:'USDT',cost_note:'合并成本核对依据'});
 assert.match(html,/100\.00 USDT/);
 assert.match(html,/已核对合并池成本/);
 assert.match(html,/合并成本核对依据/);
 assert.doesNotMatch(html,/100\.00 USD；/);
});
test('unknown cost offers entry while zero cost retains a known gain without an infinite return',()=>{
 const missing=render({cost:null,unrealized:null,unrealized_percent:null});
 assert.match(missing,/补充成本 BTC/);
 assert.doesNotMatch(missing,/unified-profit positive/);
 const zero=render({cost:'0',unrealized:'120',unrealized_percent:null});
 assert.match(zero,/\+120\.00/);
 assert.match(zero,/收益率 —/);
 assert.doesNotMatch(zero,/补充成本 BTC|Infinity|NaN/);
 assert.match(render({unrealized:null,unrealized_percent:null}),/待补行情 \/ 汇率/);
});
test('cash and duplicate rows do not show investment gains',()=>{
 for(const changes of [{category:'cash'},{excluded:true},{symbol:'ROUNDING.USD',row_kind:'adjustment'}]){
  const html=render(changes);
  assert.match(html,/不计算盈亏/);
  assert.doesNotMatch(html,/\+20\.00|补充成本/);
 }
});

test('holding leaves carry risk backgrounds inside collapsible platform branches',()=>{
 for(const risk of ['low','medium','high','unclassified']){
  const html=render({risk});
  assert.match(html,new RegExp(`holding-card risk-${risk}`));
  assert.match(html,/class="holding-branch root-branch" open=""/);
  assert.match(html,/class="holding-branch platform-branch" open=""/);
  assert.match(html,/节点背景风险说明/);
 }
});

test('known and zero costs offer shortcut even when quotes are unavailable',()=>{
 for(const changes of [{},{cost:'0'},{unrealized:null,unrealized_percent:null}]){
  assert.match(render(changes),/aria-label="修改成本 BTC"/);
 }
 for(const changes of [{category:'cash'},{excluded:true},{symbol:'ROUNDING.USD',row_kind:'adjustment'}]){
  assert.doesNotMatch(render(changes),/修改成本 BTC/);
 }
});

test('bookmark tags show category and label safely in both layouts',()=>{
 const tag={id:'tag-1',name:'Long <script>alert(1)<\/script>',group_id:'group-1',group_name:'Strategy',color:'blue'};
 const previous=globalThis.localStorage;
 try{
  for(const view of ['cards','table']){
   Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:()=>view}});
   const html=render({custom_tags:[tag]});
   assert.match(html,/bookmark-tag bookmark-blue/);
   assert.match(html,/Strategy/);
   assert.match(html,/&lt;script&gt;/);
   assert.doesNotMatch(html,/<script>/);
  }
 }finally{Object.defineProperty(globalThis,'localStorage',{configurable:true,value:previous})}
 assert.doesNotMatch(render({excluded:true,custom_tags:[tag]}),/bookmark-tag bookmark-blue/);
});

test('bookmark click selects then cancels filtering and communicates the active state',()=>{
 const tag={id:'defend',name:'防御',group_id:'strategy',group_name:'进攻/防御',color:'blue'};
 let selected='all';
 const renderBookmark=()=>BookmarkTags({row:{...row,custom_tags:[tag]},activeTag:selected,onFilter:id=>{selected=toggleTagFilter(selected,id)}});
 const button=tree=>tree.props.children[0][0];
 button(renderBookmark()).props.onClick();
 assert.equal(selected,'defend');
 let tree=renderBookmark();
 assert.equal(button(tree).props['aria-pressed'],true);
 assert.match(renderToStaticMarkup(tree),/再次点击取消筛选/);
 assert.match(renderToStaticMarkup(tree),/bookmark-selected/);
 button(tree).props.onClick();
 assert.equal(selected,'all');
 assert.equal(button(renderBookmark()).props['aria-pressed'],false);
 selected='attack';button(renderBookmark()).props.onClick();
 assert.equal(selected,'defend');
});

test('shared dimension menu and holdings support custom categories in both layouts',()=>{
 const groups=[{id:'strategy',name:'进攻/防御'},{id:'empty',name:'<Empty>'}];
 const options=renderToStaticMarkup(createElement(GroupOptions,{groups}));
 assert.match(options,/optgroup label="自定义分类"/);
 assert.match(options,/value="custom:strategy">按进攻\/防御/);
 assert.match(options,/按&lt;Empty&gt;/);
 const tag={id:'defend',name:'防御',group_id:'strategy',group_name:'进攻/防御',color:'blue'};
 const previous=globalThis.localStorage;
 try{
  for(const view of ['cards','table']){
   Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:()=>view}});
   const html=renderToStaticMarkup(createElement(HoldingsSection,{rows:[{...row,custom_tags:[tag]}],base:'USD',caption:'Test',names:{manual:'测试账户'},categories:{crypto:'加密资产'},risks:{high:'高风险'},onProfit:()=>{},onEdit:()=>{},onValue:()=>{},onExport:()=>{},group:'custom:strategy',customGroups:groups,onGroupChange:()=>{},activeTag:'defend',onTagFilter:()=>{}}));
   assert.match(html,/value="custom:strategy" selected="">按进攻\/防御/);
   assert.match(html,/aria-pressed="true" aria-label="取消筛选标签 进攻\/防御 \/ 防御"/);
   assert.match(html,/<strong>防御<\/strong>/);
   assert.match(html,/holding-branch platform-branch/);
  }
 }finally{Object.defineProperty(globalThis,'localStorage',{configurable:true,value:previous})}
});


test('same-symbol rows identify local account and source inventory in cards and list without merging',()=>{
 const previous=globalThis.localStorage;
 try{
  for(const view of ['cards','table']){
   Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:()=>view}});
   const rows=[{...row,id:'fund-usdt',symbol:'USDT',name:'USDT',account:'Synthetic Folio account',partition_label:'资金账户'},
    {...row,id:'earn-usdt',symbol:'USDT',name:'USDT',account:'Synthetic Folio account',partition_label:'活期理财'}];
   const html=renderToStaticMarkup(createElement(HoldingsSection,{rows,base:'USD',caption:'Synthetic',names:{manual:'Platform'},categories:{crypto:'Crypto'},risks:{high:'High'},onEdit:()=>{},onValue:()=>{},onExport:()=>{}}));
   assert.match(html,/USDT · Synthetic Folio account · 资金账户/);
   assert.match(html,/USDT · Synthetic Folio account · 活期理财/);
   assert.equal((html.match(view==='cards'?/<article class=/g:/<tr class="holding-row/g)||[]).length,2);
  }
 }finally{Object.defineProperty(globalThis,'localStorage',{configurable:true,value:previous})}
});

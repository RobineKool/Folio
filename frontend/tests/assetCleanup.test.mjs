import {setPlatformNames as registerPlatforms} from '../src/portfolioGrouping.ts';
registerPlatforms([{"id": "usmart", "name": "盈立 SG"}, {"id": "binance_spot", "name": "币安"}]);
import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {selectDraggedAssets,selectionIsCurrent} from '../src/assetSelection.ts';
import {holdingsTree} from '../src/portfolioGrouping.ts';

const row={id:'one',snapshot_id:'snapshot-one',symbol:'SYNTH',name:'合成股票',source:'usmart',category:'stock',risk:'high',currency:'USD',quantity:'1',value:'100',base_value:'100',weight:'100',as_of:'2026-01-01T00:00:00Z',valuation_kind:'quote',cost_source:'manual'};
test('dragging a filtered platform selects only its displayed descendants',()=>{
 const other={...row,id:'other',source:'binance_spot',snapshot_id:'snapshot-other'};
 const branch=holdingsTree([row,other],'category')[0].children.find(b=>b.rows[0].source==='usmart');
 const selection=selectDraggedAssets(branch.label,branch.rows);
 assert.deepEqual(selection.holdings,[{id:'one',snapshot_id:'snapshot-one'}]);
 assert.equal(selectionIsCurrent(selection,[{id:'other',snapshot_id:'snapshot-other'},{id:'one',snapshot_id:'updated'}]),false);
 assert.equal(selectionIsCurrent(selection,[other,row]),true);
});
test('drag selections omit receipts and rounding, deduplicate IDs and preserve revisions',()=>{
 const receipt={...row,id:'receipt',symbol:'LDBTC',hidden_by_default:true};
 const rounding={...row,id:'rounding',symbol:'ROUNDING.USD',row_kind:'adjustment'};
 const selection=selectDraggedAssets('当前分组',[row,row,receipt,rounding]);
 assert.deepEqual(selection,{label:'当前分组',holdings:[{id:'one',snapshot_id:'snapshot-one'}]});
 assert.equal(selectionIsCurrent(selection,[]),false);
 assert.equal(selectionIsCurrent({label:'empty',holdings:[]},[]),false);
});

let server,HoldingsSection,CleanupChoices;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 (await server.ssrLoadModule('/src/portfolioGrouping.ts')).setPlatformNames([{id:'usmart', name:'盈立 SG'}]);
 ({HoldingsSection}=await server.ssrLoadModule('/src/HoldingsSection.tsx'));
 ({CleanupChoices}=await server.ssrLoadModule('/src/AssetCleanup.tsx'));
});
after(async()=>{await server?.close()});
test('asset leaf and both parent levels expose drag and keyboard selection, with one trash entry',()=>{
 const html=renderToStaticMarkup(createElement(HoldingsSection,{rows:[row],base:'USD',caption:'合成数据',names:{usmart:'盈立 SG'},categories:{stock:'股票'},risks:{high:'高风险'},onEdit:()=>{},onValue:()=>{},onExport:()=>{},cleanup:{api:async()=>[],refresh:()=>{},notify:()=>{},sourceNames:{}}}));
 for(const label of ['删除与管理资产','选择移除 合成股票','选择移除 真实股票','选择移除 真实股票 · 盈立 SG'])assert.ok(html.includes(label),label);
 assert.equal((html.match(/aria-label="删除与管理资产"/g)||[]).length,1);
 assert.match(html,/<article[^>]*draggable="true"/);
 assert.equal((html.match(/<summary[^>]*draggable="true"/g)||[]).length,2);
 assert.match(html,/asset-drag-instructions/);
});
test('the chooser separates reversible portfolio management from import deletion',()=>{
 const html=renderToStaticMarkup(createElement(CleanupChoices,{onSelect:()=>{}}));
 assert.match(html,/我想要删除或恢复资产/);assert.match(html,/移除后随时恢复/);
 assert.match(html,/我想要删除同步/);assert.match(html,/连接、专用凭证及历次同步/);
});

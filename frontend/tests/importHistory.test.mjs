import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server, RemovalSummary;
before(async()=>{
  server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
  ({RemovalSummary}=await server.ssrLoadModule('/src/ImportHistory.tsx'));
});
after(async()=>{await server?.close()});
const plan={count:2,holding_count:4,accounts:['合成账户'],remaining:[],connection_notes:['专用连接和自动计划会删除。'],observation_count:1,paused_jobs:['usmart_desktop']};
const render=value=>renderToStaticMarkup(createElement(RemovalSummary,{plan:value}));

test('first-import deletion explains empty holdings, connection removal and history impact',()=>{
  const html=render(plan);
  for(const text of ['永久删除','2','4','不再有已导入的持仓','专用连接和自动计划会删除','净资产历史点','重新导入或从备份恢复'])assert.ok(html.includes(text),text);
});
test('rollback names retained source and date without suggesting the whole account is deleted',()=>{
  const html=render({...plan,connection_notes:[],remaining:[{id:'prior',account:'合成账户',method:'connector',as_of:'2026-01-01T00:00:00Z',holding_count:2}]});
  assert.match(html,/适配包同步/);assert.match(html,/2026/);assert.match(html,/2 项持仓/);
  assert.match(html,/相关自动同步将暂停/);
  assert.doesNotMatch(html,/不再有已导入的持仓|桌面关联和自动同步计划也会删除/);
});
test('account labels are escaped in removal confirmation',()=>{
  const html=render({...plan,accounts:['<script>synthetic</script>']});
  assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
});
test('connection cleanup names the chosen connection and explains retained data',()=>{
  for(const name of ['币安 · 内置 API 连接','理财通 · 网页登录','Bybit · 合成账户']){
    const html=render({...plan,desktop:false,disconnect:true,connection_name:name,
      connection_notes:['删除专用凭证，文件导入和其他连接继续保留。'],
      remaining:[{id:'file',account:'合成账户',method:'csv',as_of:'2026-01-01T00:00:00Z',holding_count:1}]});
    assert.ok(html.includes(name));assert.match(html,/删除专用凭证/);assert.match(html,/文件导入和其他连接继续保留/);
    assert.match(html,/CSV/);assert.doesNotMatch(html,/桌面关联和自动同步计划也会删除|不再有已导入的持仓/);
  }
});

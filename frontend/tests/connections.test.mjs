import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server, JobCard, Connections, SyncEventList;
before(async()=>{
  server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
  ({JobCard,Connections,SyncEventList}=await server.ssrLoadModule('/src/Connections.tsx'));
});
after(async()=>{await server?.close()});

test('timeline identifies the original connector account, package version and source error',()=>{
 const events=[{id:'connector:1',source:'dev.synthetic',name:'合成平台 · 原账户 · 文件',version:'2.0.0',at:'2026-10-26T00:00:00Z',status:'success',message:'持仓已核对并保存。'},
  {source:'fx',at:'2026-10-25T00:00:00Z',status:'success',message:'参考汇率已更新。'},
  {source:'dev.synthetic',version:'2.0.0',code:'TIMEOUT',at:'2026-10-24T00:00:00Z',status:'error',message:'读取超时，原持仓保留。'},
  {source:'dev.synthetic',code:'CANCELLED',at:'2026-10-23T00:00:00Z',status:'cancelled',message:'读取已取消。'},
  {source:'manual',at:'2026-10-22T00:00:00Z',status:'cancelled',message:'已撤销导入。'}];
 const html=renderToStaticMarkup(createElement(SyncEventList,{events,sourceNames:{fx:'参考汇率'}}));
 for(const label of ['合成平台 · 原账户 · 文件','适配包 2.0.0','错误码：TIMEOUT','参考汇率','读取超时，原持仓保留。','已取消','状态码：CANCELLED','已撤销'])assert.ok(html.includes(label),label);
});

const job={id:'binance_spot',name:'币安 · 现货',configured:true,running:false,config:{schedule:{mode:'off',minutes:30,times:['09:00'],timezone:'Asia/Hong_Kong',catch_up:true}},state:{}};
const noop=()=>{};
const card=(item,props={})=>renderToStaticMarkup(createElement(JobCard,{job:item,onSync:noop,onSettings:noop,onConnect:noop,...props}));

test('desktop tasks disclose foreground use and keep waiting/completion results visible',()=>{
  const item={...job,id:'connector:desktop',name:'合成桌面账户',adapterConnection:{protocol_version:3,kind:'desktop'}};
  const waiting=card({...item,state:{status:'waiting',message:'客户端在后台，原持仓保留'}});
  assert.match(waiting,/显示应用并同步/);
  assert.match(waiting,/等待前台/);
  assert.match(waiting,/aria-live="polite"/);
  assert.doesNotMatch(waiting,/需检查/);
  const done=card({...item,state:{status:'success',message:'已更新 8 项持仓',finished_at:'2026-10-09T01:00:00Z'}});
  assert.match(done,/同步成功/);
  assert.match(done,/已更新 8 项持仓/);
  assert.match(done,/本次结束/);
});

test('unconfigured tasks offer setup and cannot trigger sync; saved credentials do not imply a successful sync',()=>{
  const html=card({...job,configured:false});
  assert.match(html,/去配置/);
  assert.doesNotMatch(html,/立即同步/);
  assert.match(html,/尚未同步/);
  assert.match(card(job),/已就绪/);
  assert.match(card(job),/尚未同步/);
});

test('manual mode hides stale next-run timestamps and daily mode identifies schedule timezone',()=>{
  const html=card({...job,state:{next_run:'1999-12-31T12:00:00Z'}});
  assert.match(html,/手动触发/);
  assert.doesNotMatch(html,/12\/31/);
  const daily=card({...job,config:{schedule:{...job.config.schedule,mode:'daily',times:['09:00','21:00'],timezone:'UTC'}}});
  assert.match(daily,/每日 09:00、21:00/);
  assert.match(daily,/UTC/);
});

test('migrated tasks offer first review instead of executing or restoring a schedule',()=>{
 const item={...job,configured:false,adapterConnection:{protocol_version:3,migration_source:'legacy'}};
 const html=card(item);
 assert.match(html,/待核对/);assert.match(html,/继续核对/);assert.match(html,/检查连接/);
 assert.doesNotMatch(html,/立即同步|设置计划/);
 assert.match(card({...item,state:{status:'error',message:'来源格式发生变化'}}),/继续核对/);
 assert.match(card({...item,running:true}),/<button[^>]*disabled=""[^>]*>继续核对/);
});

test('in-flight requests and running jobs disable repeated sync and keep source errors escaped',()=>{
  for(const [item,props] of [[{...job,running:true},{}],[job,{pending:true}]]){
    const html=card(item,props);
    assert.match(html,/<button[^>]*disabled=""[^>]*aria-label="立即同步 币安 · 现货"/);
    assert.match(html,/同步中/);
  }
  const html=card({...job,state:{status:'error',message:'<script>alert(1)</script>'}});
  assert.match(html,/需检查/);
  assert.match(html,/&lt;script&gt;/);
  assert.doesNotMatch(html,/<script>/);
});

test('only core FX stays in the host task list; legacy tasks stay retired even with installed packages',()=>{
  const jobs=[job,{...job,id:'usmart_mail',name:'盈立邮箱'},{...job,id:'fx',name:'参考汇率'},{...job,id:'future_source',name:'未来数据源'}];
  const html=renderToStaticMarkup(createElement(Connections,{state:{jobs,events:[],installed_adapters:['org.folio.binance','org.folio.usmart'],market:null,valuation:null},api:async()=>({}),csrfToken:'',sourceNames:{},notify:noop,refresh:noop,onAdapters:noop,onImport:noop}));
  assert.ok(html.includes('立即同步 参考汇率'));
  for(const item of jobs.filter(j=>j.id!=='fx'))assert.ok(!html.includes('立即同步 '+item.name));
  assert.match(html,/role="tab" aria-selected="true" aria-controls="connection-panel-tasks"/);
  assert.match(html,/role="tabpanel" aria-labelledby="connection-tab-tasks"/);
  assert.match(html,/管理平台与适配包/);
  assert.doesNotMatch(html,/type="password"/);
});

test('uninstalled native sources stay hidden even if stale state contains their jobs',()=>{
  const jobs=['usmart_desktop','licaitong_web','binance_spot'].map(id=>({...job,id,name:id}));
  const html=renderToStaticMarkup(createElement(Connections,{state:{jobs,events:[],installed_adapters:[],market:null,valuation:null},api:async()=>({}),csrfToken:'',sourceNames:{},notify:noop,refresh:noop,onAdapters:noop,onImport:noop}));
  for(const item of jobs)assert.ok(!html.includes('立即同步 '+item.name));
  assert.match(html,/暂时没有同步任务/);
});

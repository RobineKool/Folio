import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {syncDataScopes,syncScheduleText} from '../src/syncData.ts';

let server,SyncDataSummary,adapterTasks,WizardMilestone;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({SyncDataSummary}=await server.ssrLoadModule('/src/SyncDataSummary.tsx'));
 ({adapterTasks}=await server.ssrLoadModule('/src/adapterAccounts.ts'));
 ({WizardMilestone}=await server.ssrLoadModule('/src/WizardMilestone.tsx'));
});
after(async()=>{await server?.close()});
const fields=[{scope:'web',label:'网页市值',cost:'none',pnl:'source',notes:['累计收益不能反推成本。']},{scope:'cash',label:'现金余额',cost:'not_applicable',pnl:'not_applicable',notes:[]}];
const manifest={protocol_version:3,name:'Synthetic',methods:{read:{label:'网页',sync_data:fields}},scopes:{web:{label:'网页市值'},cash:{label:'现金余额'},future:{label:'新范围'}}};

test('only selected scopes appear, with honest fallback for old hosts or new formats',()=>{
 assert.deepEqual(syncDataScopes(manifest,'read',['cash']),[fields[1]]);
 const missing=syncDataScopes(manifest,'read',['future']);
 assert.equal(missing[0].cost,'unknown');assert.equal(missing[0].pnl,'unknown');assert.equal(missing[0].label,'新范围');
 assert.equal(syncDataScopes({},'read',['cash'])[0].pnl,'unknown');
 assert.deepEqual(syncDataScopes(manifest,'read',[]),[]);
});

test('read-before-sync summary separates source returns, cost, and caveats',()=>{
 const html=renderToStaticMarkup(createElement(SyncDataSummary,{items:syncDataScopes(manifest,'read',['web'])}));
 assert.match(html,/本次可同步的数据/);assert.match(html,/成本：不提供/);assert.match(html,/来源收益：可读取/);
 assert.match(html,/持仓浮盈可由有效市值减去剩余成本计算/);
 assert.match(html,/累计收益不能反推成本/);assert.doesNotMatch(html,/现金余额/);
});

test('task cards derive the same scope-specific capability information as the wizard',()=>{
 const tasks=adapterTasks([{id:'link',adapter_id:'test',account_id:'a',protocol_version:3,method:'read',scopes:['cash'],verified:true,state:{},schedule:{mode:'off'}}],
  {installed:[{id:'test',enabled:true,manifest}]},[{id:'a',name:'Test'}]);
 assert.deepEqual(tasks[0].syncData,[fields[1]]);
 const html=renderToStaticMarkup(createElement(SyncDataSummary,{items:tasks[0].syncData,compact:true}));
 assert.match(html,/成本：不适用/);assert.match(html,/来源收益：不适用/);assert.doesNotMatch(html,/网页市值/);
});

test('a new page with an older running backend asks for restart instead of misreporting unknown capabilities',()=>{
 const old=structuredClone(manifest);delete old.methods.read.sync_data;
 const items=syncDataScopes(old,'read',['web','cash']);
 assert.ok(items.every(item=>item.cost==='restart_required'));
 const html=renderToStaticMarkup(createElement(SyncDataSummary,{items}));
 assert.match(html,/同步能力信息待更新/);assert.match(html,/系统托盘退出持仓簿/);
 assert.doesNotMatch(html,/未明确/);
});

test('creation is a single accessible milestone; names are escaped and reopened settings do not replay celebration',()=>{
 const value={kind:'task',title:'已创建同步任务',name:'<合成任务>',detail:'本次持仓已保存',fresh:true};
 const html=renderToStaticMarkup(createElement(WizardMilestone,{value}));
 assert.match(html,/role="status"/);assert.match(html,/aria-atomic="true"/);assert.match(html,/is-fresh/);
 assert.match(html,/&lt;合成任务&gt;/);assert.match(html,/wizard-milestone-icon/);
 const reopened=renderToStaticMarkup(createElement(WizardMilestone,{value:{...value,fresh:false}}));
 assert.doesNotMatch(reopened,/is-fresh/);
});

test('completion notices describe interval, daily and manual schedules',()=>{
 assert.equal(syncScheduleText({mode:'off'}),'仅手动');
 assert.equal(syncScheduleText({mode:'interval',minutes:30}),'每 30 分钟');
 assert.equal(syncScheduleText({mode:'daily',times:['09:00','16:00']}),'每日 09:00、16:00');
});

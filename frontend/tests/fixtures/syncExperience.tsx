// Synthetic only. The browser test supplies a catalog; all writes stay in memory.
import '../../src/style.css';
import '../../src/upgrade.css';
import '../../src/adapters.css';
import '../../src/reload.css';
import {useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {ConnectorWizard} from '../../src/ConnectorWizard';
import {SyncDataSummary} from '../../src/SyncDataSummary';

if(new URLSearchParams(location.search).get('ui')==='abyss'){
 await import('../../src/abyss/styles/fonts.css');
 await import('../../src/abyss/styles/base.css');
 await import('../../src/abyss/styles/controls.css');
 await import('../../src/abyss/styles/compat.css');
 await import('../../src/abyss/styles/responsive.css');
 document.documentElement.classList.add('abyss-ui');
}
const catalog=await (await fetch('/synthetic-sync-catalog')).json();
function App(){
 const [adapter,setAdapter]=useState<any>(null),[completed,setCompleted]=useState(''),[errorOnce,setErrorOnce]=useState(false);
 const [start,setStart]=useState({initialMethod:'web',initialConnection:'',initialStep:0});
 const data=useRef<any>({accounts:[],connections:[],commits:0,previews:0,schedules:0});
 const afterCommit=useRef(false), failPlanReload=useRef(false);
 const [audit,setAudit]=useState('');
 function changed(){setAudit(JSON.stringify(data.current))}
 async function api(path:string,body?:any):Promise<any>{
  const d=data.current;
  if(path==='/accounts'){
   if(body){const a={...body,id:'synthetic-account',partitions:[]};d.accounts.push(a);changed();return {id:a.id}}
   return structuredClone(d.accounts);
  }
  if(path==='/connections')return {};
  if(path==='/connectors/connections'&&!body){
   if(afterCommit.current){
    afterCommit.current=false;
    await new Promise(resolve=>setTimeout(resolve,300));
    if(failPlanReload.current){failPlanReload.current=false;throw Error('合成计划加载失败')}
   }
   return structuredClone(d.connections);
  }
  if(path.endsWith('/cancel'))return {ok:true};
  if(path.endsWith('/progress'))return {running:true,message:'正在核对合成数据'};
  if(path.endsWith('/preview')){
   d.previews++;changed();await new Promise(r=>setTimeout(r,300));
   if(errorOnce){setErrorOnce(false);throw Error('合成读取失败，本次未保存')}
   return {preview_id:'synthetic-preview',account_name:d.accounts[0].name,identity_kind:'weak',snapshots:[{partition_id:d.connections[0].scopes[0],as_of:'2026-11-18T00:00:00Z',summary:{totals:{},valuation:'source',connector_scope:d.connections[0].scopes[0]},holdings:[]}]};
  }
  if(path==='/connectors/commit'){
   afterCommit.current=true;
   d.commits++;d.connections[0]={...d.connections[0],verified:true,identity_kind:'weak',state:{last_success:'2026-11-18T00:00:00Z'}};changed();return {ok:true};
  }
  if(path.endsWith('/schedule')){d.schedules++;d.connections[0].schedule=body.schedule;changed();return {ok:true}}
  if(path.startsWith('/connectors/connections')&&body){
   d.connections=[{...d.connections[0],...body,id:'synthetic-link',protocol_version:3,authorized:true,revision:'synthetic-revision',schedule:{mode:'off'},kind:adapter.manifest.methods[body.method].kind,verified:false,credentials:{}}];changed();return {id:'synthetic-link',revision:'synthetic-revision'};
  }
  throw Error('Unexpected synthetic request: '+path);
 }
 function open(name:string,method:string){setStart({initialMethod:method,initialConnection:'',initialStep:0});setAdapter(catalog[name])}
 return <main style={{padding:20}}><h1>合成同步流程验收</h1>
  <button onClick={()=>open('licaitong','web')}>配置理财通</button>
  <button onClick={()=>open('binance','api')}>查看币安能力</button>
  <button onClick={()=>{setStart({initialMethod:'web',initialConnection:'synthetic-link',initialStep:3});setAdapter(catalog.licaitong)}}>再次同步</button>
  <label><input type="checkbox" checked={errorOnce} onChange={e=>setErrorOnce(e.target.checked)}/>下次读取失败</label>
  <label><input type="checkbox" onChange={e=>{failPlanReload.current=e.target.checked}}/>下次保存后加载计划失败</label>
  <div data-testid="task-summary"><SyncDataSummary compact items={[{scope:'sample',label:'合成持仓',cost:'calculated',pnl:'source',notes:[]},{scope:'cash',label:'合成钱包',cost:'none',pnl:'none',notes:[]}]}/></div>
  <output data-testid="audit">{audit}</output><p data-testid="completion" role="status">{completed}</p>
  {adapter&&<ConnectorWizard adapter={adapter} {...start} api={api} onChange={changed} onCompleted={setCompleted} onClose={()=>setAdapter(null)}/>}
 </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);

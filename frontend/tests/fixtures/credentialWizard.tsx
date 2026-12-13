// Local browser test fixture. Every API operation below stays in memory.
import '../../src/style.css';
import '../../src/upgrade.css';
import '../../src/adapters.css';
import {useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {ConnectorWizard} from '../../src/ConnectorWizard';
import {HoldingsSection} from '../../src/HoldingsSection';
import bybit from '../../../backend/connector_v3/packages/bybit/manifest.json';
import binance from '../../../backend/connector_v3/packages/binance/manifest.json';
import '../../src/reload.css';

function App(){
 const [adapter,setAdapter]=useState<any>(null),[audit,setAudit]=useState({saves:0,configures:0,previews:0,commits:0,cancels:0,connectionReads:0,progressReads:0,creates:0});
 const [initialLink,setInitialLink]=useState('');
 const connections=useRef<any[]>([]);const [failSave,setFailSave]=useState(false);
 function setConnections(value:any){connections.current=typeof value==='function'?value(connections.current):value}
 const account={id:'synthetic-local',platform_id:adapter?.id,name:'Synthetic Folio account',partitions:[]};
 function change(key:keyof typeof audit){setAudit(v=>({...v,[key]:v[key]+1}))}
 async function api(path:string,body?:any):Promise<any>{
  if(path==='/accounts')return [account];
  if(path==='/connections')return {};
  if(path==='/connectors/connections'&&!body){change('connectionReads');return structuredClone(connections.current)}
  if(path.endsWith('/progress')){change('progressReads');return {running:true,message:'读取并核对所选范围'}}
  if(path.endsWith('/cancel')){change('cancels');return {ok:true}}
  if(path.endsWith('/credentials')){
   if(failSave){setFailSave(false);throw Error('合成保存失败，原凭证保留')}
   change('saves');setConnections((v:any[])=>v.map((c:any)=>({...c,revision:c.revision+'c',credentials:{api:true}})));return {ok:true};
  }
  if(path.endsWith('/preview')){
   change('previews');await new Promise(resolve=>setTimeout(resolve,2300));
   return {preview_id:'synthetic-preview',account_name:account.name,identity_kind:'stable',snapshots:connections.current[0].scopes.map((scope:string)=>({partition_id:scope,as_of:'2026-10-28T00:00:00Z',summary:{totals:{},connector_scope:scope,valuation:'quantity'},holdings:[]}))};
  }
  if(path==='/connectors/commit'){change('commits');setConnections((v:any[])=>v.map((c:any)=>({...c,verified:true,identity_kind:'stable'})));return {ok:true}}
  if(path.endsWith('/schedule'))return {ok:true};
  if(path.startsWith('/connectors/connections')&&body){
   change('configures');if(path==='/connectors/connections')change('creates');const old=connections.current[0];
   const c={...old,...body,id:'synthetic-link',revision:(old?.revision||'r')+'n',schedule:{mode:'off'},verified:false,credentials:old?.credentials||{api:false}};
   setConnections([c]);return {id:c.id,revision:c.revision};
  }
  throw Error('Unexpected synthetic API path');
 }
 const row:any={name:'USDT',symbol:'USDT',source:'synthetic',account:account.name,category:'stablecoin',risk:'low',currency:'USD',quantity:'10',value:'10',base_value:'10',cost:null,unrealized:null,unrealized_percent:null,weight:'50',as_of:'2026-10-28T00:00:00Z',valuation_kind:'source',method:'connector',liquidity:'investment'};
 return <main style={{padding:20}}><h1>仅合成数据 · 凭证与来源验收</h1>
  <button onClick={()=>{setInitialLink('');setConnections([]);setAdapter({id:bybit.id,active:'synthetic-digest',permissions:'synthetic-permissions',manifest:bybit})}}>测试 Bybit</button>
  <button onClick={()=>{setInitialLink('');setConnections([]);setAdapter({id:binance.id,active:'synthetic-digest',permissions:'synthetic-permissions',manifest:binance})}}>测试币安</button>
  <button onClick={()=>{setConnections([{id:'synthetic-advanced',adapter_id:binance.id,account_id:'synthetic-local',method:'stock_history',scopes:['stocks'],config:{},revision:'synthetic-revision',schedule:{mode:'off'},credentials:{api:true},verified:false}]);setInitialLink('synthetic-advanced');setAdapter({id:binance.id,active:'synthetic-digest',permissions:'synthetic-permissions',manifest:binance})}}>查看已有高级连接</button>
  <label><input type="checkbox" checked={failSave} onChange={e=>setFailSave(e.target.checked)}/>普通保存失败替身</label>
  <output data-testid="audit">{JSON.stringify(audit)}</output>
  <HoldingsSection rows={[{...row,id:'fund',partition_label:'资金账户'},{...row,id:'earn',partition_label:'活期理财'}]} base="USD" caption="Synthetic only" names={{synthetic:'Synthetic platform'}} categories={{stablecoin:'稳定币'}} risks={{low:'低风险'}} onEdit={()=>{}} onValue={()=>{}} onExport={()=>{}}/>
  {adapter&&<ConnectorWizard adapter={adapter} initialConnection={initialLink} initialAccount={account.id} api={api} onChange={()=>{}} onClose={()=>setAdapter(null)}/>}
 </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);

// Authored UI test only. All requests and ticker permissions stay in memory.
import '../../src/style.css';
import '../../src/upgrade.css';
import '../../src/adapters.css';
import '../../src/reload.css';
import {useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {MarketBar} from '../../src/PortfolioTools';

function App(){
 const approved=useRef<string[]>([]),[audit,setAudit]=useState({approvals:0,refreshes:0}),[message,setMessage]=useState('');
 const items=[{id:'1'.repeat(32),symbol:'MSFT',account:'Synthetic local account'},{id:'2'.repeat(32),symbol:'ORCL',account:'Synthetic local account'}];
 async function api(path:string,body?:any){
  if(path==='/market/approvals'&&!body)return {revision:'0'.repeat(64),items:items.filter(v=>!approved.current.includes(v.id))};
  if(path==='/market/approvals'){approved.current.push(...body.selected);setAudit(v=>({...v,approvals:v.approvals+body.selected.length}));return {ok:true}}
  if(path==='/market/refresh'){setAudit(v=>({...v,refreshes:v.refreshes+1}));return {started:true}}
  throw Error('Unexpected synthetic path');
 }
 return <main style={{padding:12}}><h1>仅合成数据 · 公开行情授权</h1><MarketBar status={{running:false,state:{message:'Synthetic market'},settings:{include_estimates:true}}} valuation={{}} api={api} onChange={()=>{}} notify={setMessage}/><output data-testid="audit">{JSON.stringify(audit)}</output><p role="status">{message}</p></main>;
}
createRoot(document.getElementById('root')!).render(<App/>);

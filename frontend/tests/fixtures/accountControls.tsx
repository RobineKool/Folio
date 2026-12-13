// In-memory UI fixture. No vault, credential file, platform API or external URL.
import '../../src/style.css';
import '../../src/reload.css';
import '../../src/adapters.css';
import '../../src/account-wizard.css';
import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AccountManager} from '../../src/AccountManager';
import {AdapterUpdateControl} from '../../src/Adapters';
function App(){
 const [accounts,setAccounts]=useState<any[]>([{id:'empty',name:'SYNTHETIC Empty',platform_id:'synthetic',partitions:['holdings'],has_imports:false},
  {id:'keep',name:'SYNTHETIC Imported',platform_id:'synthetic',partitions:['holdings'],has_imports:true},...Array.from({length:2},(_,i)=>({id:'saved'+i,name:'SYNTHETIC Saved '+i,platform_id:'synthetic',partitions:['holdings'],has_imports:true})),{id:'solo',name:'SYNTHETIC Single account',platform_id:'synthetic-other',partitions:['holdings'],has_imports:true}]);
 const [releases,setReleases]=useState<any[]>([]),[reviewed,setReviewed]=useState(''),[deletions,setDeletions]=useState(0);
 async function api(path:string,body?:unknown){
  if(path==='/accounts/empty/removal')return {revision:'synthetic-review',connections:1,credentials:1,diagnostic_records:0};
  if(path==='/accounts/empty/remove'&&body){setAccounts(a=>a.filter(row=>row.id!=='empty'));setDeletions(v=>v+1);return {ok:true}}
  throw Error('Synthetic API path is not implemented');
 }
 return <main style={{padding:24}}><h1>全部为合成数据 · 账户与更新控件</h1><output data-testid="audit">{JSON.stringify({accounts:accounts.length,deletions,reviewed})}</output>
  <AccountManager accounts={accounts} platforms={[{id:'synthetic',name:'Synthetic platform'},{id:'synthetic-other',name:'Other synthetic platform'}]} catalog={{installed:[]}} connections={[]} onConfigure={()=>{}} api={api}/>
  <section className="panel" aria-label="Synthetic package management"><h2>管理适配包 · 合成示例</h2><AdapterUpdateControl adapter={{id:'org.folio.binance',official:true,update_channel:'bundled',manifest:{}}} busy={false}
   onCheck={()=>setReleases([{digest:'synthetic-update',version:'2.4.0'}])} releases={releases} onReview={r=>setReviewed(r.version)}/></section>
 </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);

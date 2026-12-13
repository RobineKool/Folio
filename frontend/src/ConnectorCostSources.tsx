import {useEffect,useRef,useState} from 'react';
import {AccountWizard} from './AccountWizard';
import type {AdapterApi} from './adapterAccounts';
import {deferredApiMethod} from './connectorConfig';

export function costSources(catalog:any,connections:any[],accounts:any[]){
 return (catalog?.installed||[]).filter((adapter:any)=>adapter.enabled&&!adapter.missing&&!adapter.uninstalled&&adapter.manifest.protocol_version===3)
  .flatMap((adapter:any)=>Object.entries(adapter.manifest.methods).filter(([,method]:[string,any])=>!!method.proof?.activity?.costs)
   .map(([id,method]:[string,any])=>({adapter,method:id,label:method.label,pool:method.proof.activity.costs.label,
    scopes:method.proof.activity.scopes.map((scope:string)=>adapter.manifest.scopes[scope].label),
    canCreate:!deferredApiMethod(method),
    connections:connections.filter(connection=>connection.adapter_id===adapter.id&&connection.method===id)
     .map(connection=>({...connection,account_name:accounts.find(account=>account.id===connection.account_id)?.name||'账户'}))}))
   .filter(source=>source.canCreate||source.connections.length>0));
}

export function costWizardStart(source:any,connection?:any){
 return {initialMethod:source.method,initialAccount:connection?.account_id,initialConnection:connection?.id,
  initialStep:connection?(connection.verified?3:2):0};
}

export function CostSourceCards({sources,onConfigure}:{sources:any[];onConfigure:(source:any,connection?:any)=>void}){
 if(!sources.length)return null;
 return <section className="cost-connector-sources" aria-label="合并成本同步来源"><h3>合并成本同步来源</h3><p className="help">保存持仓后，首次成本仍需单独确认。高级 API 成本方式暂不提供新建入口；已有连接和历史保留。</p>
  <div className="cost-source-grid">{sources.map(source=><div key={source.adapter.id+':'+source.method}>
   <strong>{source.adapter.manifest.name} · {source.label}</strong><p>{source.pool} · {source.scopes.join('、')}</p>
   <div className="cost-source-links">{source.connections.map((connection:any)=><div className="cost-source-link" key={connection.id}><span>{connection.account_name} · {connection.running?'正在读取':connection.verified?'已核对':'待核对'}</span> <button className="secondary" disabled={connection.running} onClick={()=>onConfigure(source,connection)}>{connection.verified?'读取并核对':'继续配置'}</button></div>)}</div>
   {source.canCreate!==false&&<button className="secondary" onClick={()=>onConfigure(source)}>配置账户</button>}
  </div>)}</div>
 </section>;
}

export function ConnectorCostSources({api,revision,onChange,onAvailability}:{api:AdapterApi;revision:string;onChange:()=>void;onAvailability?:(available:boolean)=>void}){
 const [sources,setSources]=useState<any[]>([]),[error,setError]=useState(''),[selected,setSelected]=useState<any>(null),[generation,setGeneration]=useState(0);
 const opener=useRef<HTMLElement|null>(null),[completion,setCompletion]=useState('');
 useEffect(()=>{let live=true;let timer:ReturnType<typeof setTimeout>|undefined;
  async function load(){try{
   const [catalog,connections,accounts]=await Promise.all([api('/adapters'),api('/connectors/connections'),api('/accounts')]);
   if(live){const next=costSources(catalog,connections,accounts);setSources(next);setError('');onAvailability?.(next.length>0);
    if(next.some((source:any)=>source.connections.some((connection:any)=>connection.running)))timer=setTimeout(()=>void load(),5000);
   }
  }catch(error){if(live){setError((error as Error).message);onAvailability?.(true)}}}
  void load();return()=>{live=false;clearTimeout(timer)}
 },[api,revision,generation,onAvailability]);
 function configure(source:any,connection?:any){opener.current=document.activeElement as HTMLElement;setSelected({source,connection})}
 function changed(){setGeneration(value=>value+1);onChange()}
 return <><CostSourceCards sources={sources} onConfigure={configure}/>
  {selected&&<AccountWizard adapter={selected.source.adapter} {...costWizardStart(selected.source,selected.connection)} api={api} returnFocus={opener.current} onChange={changed} onCompleted={setCompletion} onClose={()=>{setSelected(null);setGeneration(value=>value+1)}}/>}
  {completion&&<p className="notice" role="status">{completion}</p>}
  {error&&<p className="notice danger" role="alert">{error}</p>}
 </>;
}

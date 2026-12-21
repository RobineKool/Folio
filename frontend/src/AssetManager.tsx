import {useEffect,useState} from 'react';
import {selectionIsCurrent,type AssetSelection} from './assetSelection';
import './assetManager.css';

type Scope={snapshot_id:string;platform_id:string;platform:string;account:string;partition:string;removed:boolean;has_liabilities:boolean;holdings:{id:string;symbol:string;name:string;quantity:string|null;currency:string;removed:boolean}[]};
type Api=(path:string,body?:unknown)=>Promise<any>;
export function AssetManagerPanel({api,onClose,onChange,onBusyChange,initialSelection}:{api:Api;onClose:()=>void;onChange:(removedIds?:string[],platforms?:string[])=>void;onBusyChange:(busy:boolean)=>void;initialSelection?:AssetSelection}){
 const [items,setItems]=useState<Scope[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false),[loading,setLoading]=useState(true),[message,setMessage]=useState('');
 const [removed,setRemoved]=useState(false),[mode,setMode]=useState('assets'),[selected,setSelected]=useState<string[]>([]),[confirming,setConfirming]=useState(false),[search,setSearch]=useState('');
 const load=async()=>{setLoading(true);try{setItems(await api('/assets/manage'))}finally{setLoading(false)}};
 useEffect(()=>{let alive=true;void api('/assets/manage').then((value:Scope[])=>{
  if(!alive)return;setItems(value);
  if(initialSelection){
   const current=value.flatMap(s=>s.holdings.filter(h=>!h.removed).map(h=>({id:h.id,snapshot_id:s.snapshot_id})));
   if(selectionIsCurrent(initialSelection,current)){setSelected(initialSelection.holdings.map(h=>h.id));setConfirming(true)}
   else setError('持仓已更新或部分资产已移除，请重新选择后确认。');
  }
 }).catch(e=>{if(alive)setError(e.message)}).finally(()=>{if(alive)setLoading(false)});return()=>{alive=false}},[]);
 const groups=Array.from(new Set(items.map(s=>s.platform_id))).map(id=>({id,name:items.find(s=>s.platform_id===id)!.platform,scopes:items.filter(s=>s.platform_id===id)}));
 const toggle=(id:string)=>setSelected(old=>old.includes(id)?old.filter(x=>x!==id):[...old,id]);
 const reset=()=>{setSelected([]);setConfirming(false);setError('');setMessage('')};
 const rows=items.flatMap(s=>s.holdings.map(h=>({...h,snapshot_id:s.snapshot_id,platform:s.platform,account:s.account,partition:s.partition})));
 const choices=rows.filter(h=>selected.includes(h.id));
 const platformChoices=groups.filter(g=>selected.includes(g.id));
 async function save(){setBusy(true);onBusyChange(true);setError('');try{
   await api('/assets/visibility',{action:removed?'restore':'remove',...(mode==='platforms'?{platforms:selected}:{holdings:choices.map(h=>({id:h.id,snapshot_id:h.snapshot_id}))})});
   const removedIds=removed?[]:mode==='platforms'?platformChoices.flatMap(g=>g.scopes.flatMap(s=>s.holdings.map(h=>h.id))):choices.map(h=>h.id);
   setSelected([]);setConfirming(false);setMessage(removed?'已重新纳入资产统计。':'已从资产总览和统计中移除，历史记录保留。');onChange(removedIds,!removed&&mode==='platforms'?selected:[]);await load();
 }catch(e){setError((e as Error).message)}finally{setBusy(false);onBusyChange(false)}}
 return <><div className="modal-body">
  {initialSelection&&confirming&&<div className="cleanup-selection-note">本次选择：<strong>{initialSelection.label}</strong> · {selected.length} 项当前显示的资产</div>}
  <p className="help">移除后不再计入总览、资产合计和配置图，历史记录保留。定时同步不会重新纳入；手动同步成功或重新导入当前持仓后，可加回对应账户范围，也可在这里直接恢复。</p>
  {error&&<p role="alert" className="notice danger">{error}<button className="text-button" disabled={busy} onClick={()=>{reset();void load().catch(e=>setError(e.message))}}>刷新列表</button></p>}
  {message&&<p role="status" className="notice">{message}</p>}
  {confirming?<><h3>{removed?'确认重新纳入':'确认移除'} {selected.length} {mode==='platforms'?'个平台':'项资产'}</h3><ul className="asset-confirm-list">{mode==='platforms'?platformChoices.map(g=><li key={g.id}>{g.name} · {g.scopes.reduce((n,s)=>n+s.holdings.length,0)} 项资产</li>):choices.map(h=><li key={h.id}>{h.name}（{h.symbol}）· {h.platform} / {h.account}</li>)}</ul><p className="notice">{removed?'恢复后按最近保留的持仓和价格重新计算；需要最新持仓时请手动同步。':mode==='platforms'?'整个平台的当前资产和负债将退出统计。此操作不会删除券商资产、账户配置或历史结单。':'只移除选中的持仓；账户负债仍保留。需要一并移除负债时，请选择整个平台。'}</p></>:<>
   <div className="tabs" aria-label="纳入状态">{[false,true].map(value=><button disabled={busy} key={String(value)} className={removed===value?'active':''} onClick={()=>{reset();setRemoved(value)}}>{value?'已移除':'已纳入'}</button>)}</div>
   <div className="asset-controls"><label>管理范围<select disabled={busy} value={mode} onChange={e=>{reset();setMode(e.target.value)}}><option value="assets">选择单项资产</option><option value="platforms">选择整个平台</option></select></label><label>搜索<input disabled={busy} placeholder="平台、名称或代码" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
   {loading?<p role="status">正在读取资产…</p>:<div className="asset-choices">{groups.map(g=>{
    const visible=g.scopes.flatMap(s=>s.holdings.map(h=>({...h,account:s.account,partition:s.partition}))).filter(h=>h.removed===removed&&(g.name+' '+h.name+' '+h.symbol).toLowerCase().includes(search.toLowerCase()));
    const hasScope=g.scopes.some(s=>s.removed===removed&&(s.has_liabilities||s.holdings.length===0));
    if(!visible.length&&!(mode==='platforms'&&hasScope&&g.name.toLowerCase().includes(search.toLowerCase())))return null;
    return <section key={g.id} className="asset-platform"><h3>{mode==='platforms'?<label><input type="checkbox" checked={selected.includes(g.id)} onChange={()=>toggle(g.id)}/>{g.name}<small>全部账户与分区 · 含负债</small></label>:g.name}</h3>{mode==='assets'&&visible.map(h=><label className="asset-choice" key={h.id}><input type="checkbox" checked={selected.includes(h.id)} onChange={()=>toggle(h.id)}/><span><strong>{h.name}</strong><small>{h.symbol} · {h.account} · {h.partition}</small></span><span>数量 {h.quantity??'未知'}<small>计价 {h.currency}</small></span></label>)}{mode==='platforms'&&<p className="help">{g.scopes.reduce((n,s)=>n+s.holdings.length,0)} 项资产 · {g.scopes.length} 个来源范围</p>}</section>
   })}{!rows.some(h=>h.removed===removed)&&!items.some(s=>s.removed===removed&&s.has_liabilities)&&<p className="help">{removed?'没有已移除的资产。':'尚无已纳入的资产。'}</p>}</div>}
  </>}
 </div><div className="modal-actions"><span aria-live="polite">已选择 {selected.length} {mode==='platforms'?'个平台':'项资产'}</span><button className="secondary" disabled={busy} onClick={confirming?()=>setConfirming(false):onClose}>{confirming?'返回选择':'关闭'}</button><button className="primary" disabled={busy||loading||!selected.length} onClick={confirming?save:()=>setConfirming(true)}>{busy?'正在保存…':confirming?(removed?'确认重新纳入':'确认移除'):(removed?'重新纳入所选':'移除所选')}</button></div></>
}

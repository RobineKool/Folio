import {costFeatures, money, when} from './costFormat';
import {useEffect, useState} from 'react';
import {Check, CircleHelp} from 'lucide-react';
import './costs.css';
import {ConnectorCosts} from './ConnectorCosts';

type Api=(path:string,body?:unknown,method?:string)=>Promise<any>;
type Props={api:Api;revision:string;onChange:()=>void};
export function CostAutomation({api,revision,onChange}:Props){
 const [data,setData]=useState<any>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [action,setAction]=useState<any>(null),[checked,setChecked]=useState(false);
 useEffect(()=>{let active=true;api('/costs').then(d=>{if(active)setData(d)}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[api,revision]);
 async function reload(){setData(await api('/costs'));onChange()}
 function select(next:any){setAction(next);setChecked(false);setError('')}
 async function confirm(){
  if(!checked||!action)return;setBusy(true);setError('');
  try{
   await api('/costs/carry',{holding_id:action.holding_id,snapshot_id:action.snapshot_id,previous_snapshot_id:action.previous_snapshot_id,cost:action.cost,confirmed_no_activity:true});
   setAction(null);setChecked(false);await reload();
  }catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 const features = costFeatures(data);
 return <section className="panel cost-automation" aria-label="成本自动化">
  <div className="section-head"><div><h2>成本自动化</h2><p>保留来源依据，按剩余持仓计算浮动盈亏</p></div><span className="subtle-pill">移动平均成本</span></div>
  <div className="cost-source-grid">
      {data && !features.statement && !features.carry && <p className="am-sub">可在持仓明细中手动填写成本。启用提供成本依据的同步任务后，这里会显示核对结果。</p>}
   {features.statement && <div><strong>结单成本自动计算</strong>{!!data?.providers?.statement?.length&&<p>{data.providers.statement.join(' · ')}</p>}<p>结单中的成交、逐项费用与汇总对平后自动计入；连续结单继续维护。缺少期初或交易日期中断时暂停。</p><span className="status success">{data?.statement_known??'—'} 项由结单自动计算</span></div>}
   {features.carry && <div><strong>沿用上期成本</strong>{!!data?.providers?.carry?.length&&<p>{data.providers.carry.join(' · ')}</p>}<p>两次完整记录的份额相同、期间活动经人工核对后，可沿用上期成本。份额变化、网页未提供数量或缺少成本依据时，继续保持未知。</p><span className="status">{data?.carry.length??'—'} 项可沿用上期成本</span></div>}
  </div>
  <ConnectorCosts api={api} revision={revision} onChange={onChange}/>
  {!!data?.carry.length&&<div className="cost-carry"><h3>份额未变 · 等待核对</h3>{data.carry.map((c:any)=><div key={c.holding_id}><span><strong>{c.name}</strong><small>{[c.provider,c.account].filter(Boolean).join(' · ')}</small><small>{c.symbol} · {c.quantity} 份 · 上期 {when(c.previous_as_of)}</small></span><span>{money(c.cost)} {c.currency}</span><button className="secondary" onClick={()=>select(c)}>核对并沿用</button></div>)}</div>}
  {action&&<CostCarryConfirm action={action} checked={checked} busy={busy} onToggle={setChecked} onCancel={()=>setAction(null)} onConfirm={confirm}/>}
  {error&&<div className="notice danger" role="alert">{error}</div>}
  <p className="cost-foot"><CircleHelp size={15}/>自动计算不了的成本会保留空缺。下方明细可补录首次成本；现金分红、已实现收益与期间回报率另需完整历史。</p>
 </section>;
}

export function CostCarryConfirm({action,checked,busy,onToggle,onCancel,onConfirm}:{action:any;checked:boolean;busy:boolean;onToggle:(next:boolean)=>void;onCancel:()=>void;onConfirm:()=>void}){
 return <div className="cost-confirm" role="region" aria-label="确认成本依据">
  <h3>{action.name} · 沿用上期成本</h3>
  <p>确认金额：<strong>{money(action.cost)} {action.currency}</strong></p>
  {action.confirmation_note&&<p className="help">来源补充说明：{action.confirmation_note}</p>}
  <label className="cost-check"><input type="checkbox" checked={checked} onChange={e=>onToggle(e.target.checked)}/><span>我确认两份来源记录之间没有影响持仓成本的业务变化。</span></label>
  <div className="cost-confirm-actions"><button className="secondary" onClick={onCancel} disabled={busy}>取消</button><button className="primary" disabled={!checked||busy} onClick={onConfirm}><Check size={15}/>{busy?'保存中…':'确认保存成本'}</button></div>
 </div>;
}

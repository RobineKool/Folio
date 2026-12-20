import {useEffect, useState} from 'react';
import {Check, CircleHelp} from 'lucide-react';
import './costs.css';
import {ConnectorCosts} from './ConnectorCosts';

type Api=(path:string,body?:unknown,method?:string)=>Promise<any>;
type Props={api:Api;revision:string;onChange:()=>void};
const money=(value:string|number|null,digits=2)=>value==null?'—':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:digits,minimumFractionDigits:digits});
const when=(stamp:number|string)=>new Date(stamp).toLocaleString('zh-CN',{hour12:false});
const kinds:Record<string,string>={buy:'买入 / 兑入',sell:'卖出 / 兑出',reward:'理财收益',deposit:'充值 / 转入',withdraw:'提现 / 转出',unsupported:'待核对兑换'};

export function LegacyCostReport({report}:{report:any}){
 return <section aria-label="旧版成本记录">
  <div className="cost-report-head"><h3>旧版流水记录（只读）</h3><span>{report.flow_count} 条 · {when(report.at)}</span></div>
  <p className="notice">此报告记录当时的流水和已保存成本。下表中未应用的候选金额仅供追溯。</p>
  <p className="help">历史查询 {when(report.start)} 至 {when(report.through)}。现货交易对：{report.pairs.join('、')||'暂无可查询 USDT 对'}；另查闪兑、充值、提现与 理财收益，未覆盖全部业务。</p>
  <div className="table-wrap"><table><thead><tr><th>标的</th><th className="num">当时三钱包数量</th><th className="num">流水推算数量</th><th className="num">历史剩余成本 · USDT</th><th>历史核对结果</th></tr></thead><tbody>{report.rows.map((r:any)=><tr key={r.asset}><td><strong>{r.asset}</strong><small>{r.trades} 笔成交 · 收益 {money(r.rewards,8)}</small></td><td className="num">{money(r.quantity,8)}</td><td className="num">{money(r.reconstructed_quantity,8)}</td><td className="num">{money(r.applied?r.applied_cost:r.candidate_cost)}</td><td className="cost-reason"><span className="status">{r.applied?'历史已确认基线':r.candidate_cost!==null?'历史候选（未应用）':'历史存在缺口'}</span><small>{r.reason}</small>{r.reward_evidence&&<small>收益依据：{r.reward_evidence}</small>}</td></tr>)}</tbody></table></div>
  <details className="cost-flows"><summary>查看已读取流水（{report.flow_count} 条）</summary><div className="table-wrap"><table><thead><tr><th>时间</th><th>业务</th><th>标的 / 数量</th><th>成交金额 · USDT</th><th>手续费</th></tr></thead><tbody>{report.flows.map((f:any)=><tr key={f.id}><td>{when(f.time)}</td><td>{kinds[f.kind]}{f.note&&<small>{f.note}</small>}</td><td>{f.asset} · {money(f.quantity,8)}</td><td>{f.kind==='buy'||f.kind==='sell'?money(f.amount,8):'—'}</td><td>{Number(f.fee)>0?`${money(f.fee,8)} ${f.fee_asset}`:'—'}</td></tr>)}</tbody></table></div></details>
 </section>;
}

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
 const report=data?.archive;
 return <section className="panel cost-automation" aria-label="成本自动化">
  <div className="section-head"><div><h2>成本自动化</h2><p>保留来源依据，按剩余持仓计算浮动盈亏</p></div><span className="subtle-pill">移动平均成本</span></div>
  <div className="cost-source-grid">
   <div><strong>结单成本自动计算</strong>{!!data?.providers?.statement?.length&&<p>{data.providers.statement.join(' · ')}</p>}<p>结单中的成交、逐项费用与汇总对平后自动计入；连续结单继续维护。缺少期初或交易日期中断时暂停。</p><span className="status success">{data?.statement_known??'—'} 项由结单自动计算</span></div>
   <div><strong>资产证明成本沿用</strong>{!!data?.providers?.carry?.length&&<p>{data.providers.carry.join(' · ')}</p>}<p>完整资产证明的份额相同、期间活动经人工核对后，可沿用上期成本。份额变化、网页未提供数量或缺少成本依据时，继续保持未知。</p><span className="status">{data?.carry.length??'—'} 项可沿用上期成本</span></div>
  </div>
  <ConnectorCosts api={api} revision={revision} onChange={onChange}/>
  {!!data?.carry.length&&<div className="cost-carry"><h3>份额未变 · 等待核对</h3>{data.carry.map((c:any)=><div key={c.holding_id}><span><strong>{c.name}</strong><small>{[c.provider,c.account].filter(Boolean).join(' · ')}</small><small>{c.symbol} · {c.quantity} 份 · 上期 {when(c.previous_as_of)}</small></span><span>{money(c.cost)} {c.currency}</span><button className="secondary" onClick={()=>select(c)}>核对并沿用</button></div>)}</div>}
  {report&&<LegacyCostReport report={report}/>}
  {action&&<div className="cost-confirm" role="region" aria-label="确认成本依据">
   <h3>{action.name} · 沿用上期成本</h3>
   <p>确认金额：<strong>{money(action.cost)} {action.currency}</strong></p>
   <label className="cost-check"><input type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/><span>我确认两份证明之间没有申购、赎回、分红再投资或其他成本变动。</span></label>
   <div className="cost-confirm-actions"><button className="secondary" onClick={()=>setAction(null)} disabled={busy}>取消</button><button className="primary" disabled={!checked||busy} onClick={confirm}><Check size={15}/>{busy?'保存中…':'确认保存成本'}</button></div>
  </div>}
  {error&&<div className="notice danger" role="alert">{error}</div>}
  <p className="cost-foot"><CircleHelp size={15}/>自动计算不了的成本会保留空缺。下方明细可补录首次成本；现金分红、已实现收益与期间回报率另需完整历史。</p>
 </section>;
}

import {archivedCostLabels} from './legacySources.ts';
import {useState} from 'react';
import {Pencil, Check} from 'lucide-react';
import {EditorDialog} from './CustomTags';
import type {Row} from './main';
import {allocationTooltip, type HoldingBranch} from './portfolioGrouping';
import {useAllocationLabelTooltip} from './AllocationLabelTooltip';
import {profitSummary, profitAmount, profitTone, platformProfitLabel} from './profitSummary';
import './profit.css';

export function ProfitDisplay({row,base,onEdit}:{row:Row;base:string;onEdit?:(row:Row)=>void}){
 const amount=row.pnl_amount??row.unrealized,currency=row.pnl_currency||base;
 const source=row.pnl_source||(row.cost==null?'unknown':'cost'),manual=source.startsWith('manual');
 const costSource=({...archivedCostLabels,partitions:'分区合计',connector_pool:'已核对合并池成本',statement_trades:'结单成交含费用',manual:'手动核对成本'} as Record<string,string>)[row.cost_source]||'成本依据';
 const evidence=[row.pnl_note,row.cost_note,row.cost!=null?`${costSource} · ${Number(row.cost).toFixed(2)} ${row.cost_currency||row.currency}`:''].filter(Boolean).join('；');
 return <div className={'holding-pnl unified-profit '+profitTone(amount)} title={evidence}>
  <span>持仓盈亏<strong>{profitAmount(amount)} <small>{currency}</small></strong></span>
  <span className="profit-secondary"><span>{row.pnl_rate_estimated?'参考收益率':'收益率'} {profitAmount(row.unrealized_percent)}{row.unrealized_percent!=null?'%':''}</span><small>{manual?'手动 · 同步保留':source==='platform'?platformProfitLabel(row):source==='unknown'?'待补充成本或盈亏':amount==null?'待补行情 / 汇率':'按成本计算'}{row.valuation_kind==='estimate'?' · 估算':''}</small>{row.pnl_needs_review&&<small className="profit-review">持仓数量已变化，请核对</small>}</span>
  {onEdit&&<button className="pnl-edit" onClick={()=>onEdit(row)} aria-label={'修改盈亏 '+row.symbol}><Pencil size={12}/>修改盈亏</button>}
 </div>;
}

export function AllocationLegend({groups,total,gross,dimension,moving,base,colors,selection,showProfit,onSelect}:{groups:HoldingBranch[];total:number;gross:number;dimension:string;moving:boolean;base:string;colors:string[];selection:string|null;showProfit:boolean;onSelect:(key:string)=>void}){
 const {target,trigger,render}=useAllocationLabelTooltip(dimension,moving);
 const detail=target && groups.find(g=>g.key===target.key);
 return <div className={'legend'+(showProfit?' with-profit':'')}>{groups.map((g,i)=>{
  const p=profitSummary(g.rows);
  return <button className="legend-row" key={g.key} aria-label={'筛选'+g.label} aria-pressed={selection===g.key} {...trigger(g.key)} onClick={()=>onSelect(g.key)}>
   <span className="dot" style={{background:colors[i%colors.length]}}/><span>{g.label}</span><strong>{(g.value/total*100).toFixed(1)}%</strong><small>{g.value.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})}</small>
   {showProfit&&<span className="allocation-profit" aria-label={g.label+'盈亏'}>
    <span className={'allocation-profit-value '+profitTone(p.amount)}><span>盈亏</span><b>{profitAmount(p.amount)}</b><small>{base}</small></span>
    <span className={'allocation-profit-rate '+profitTone(p.amount)}>{p.estimated?'参考收益率':'收益率'} <b>{profitAmount(p.percent)}{p.percent!==null?'%':''}</b></span>
    {p.known<p.count&&<small className="profit-coverage">{p.known?`已知 ${p.known} / ${p.count} 项`:'暂无盈亏数据'}</small>}{!p.count&&<small className="profit-coverage">现金不计盈亏</small>}
   </span>}
  </button>
 })}{render(detail ? allocationTooltip(detail.label,detail.rows,base,gross,total) : '')}</div>;
}

export function ProfitModal({row,base,api,onClose,onDone}:{row:Row;base:string;api:(path:string,body?:unknown)=>Promise<any>;onClose:()=>void;onDone:()=>void}){
 const initial=row.pnl_currency===row.currency?row.pnl_amount:base===row.currency?row.unrealized:null;
 const [amount,setAmount]=useState(initial??''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const value=row.value==null?null:Number(row.value),profit=amount.trim()===''?null:Number(amount);
 const percent=value!==null&&profit!==null&&Number.isFinite(profit)&&value-profit>0?profit/(value-profit)*100:null;
 async function save(mode:'amount'|'auto'){
  setBusy(true);setError('');try{await api('/holdings/'+row.id+'/profit',{snapshot_id:row.snapshot_id,mode,amount:mode==='auto'?null:amount});onDone()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <EditorDialog title={'修改盈亏 · '+row.symbol} onClose={onClose}><div className="modal-body"><p className="muted">{row.name}</p>
  <label className="field">持仓盈亏（{row.currency}）<input autoFocus type="number" step="any" value={amount} onChange={e=>setAmount(e.target.value)} placeholder="盈利填正数，亏损填负数"/></label>
  <p>参考收益率：{profitAmount(percent)}{percent!==null?'%':''}</p>
  <p className="help">保存后固定使用此盈亏金额，后续同步和行情更新不会覆盖；持仓市值与数量仍正常更新。参考收益率按盈亏 ÷（当前市值 − 盈亏）计算，分母不大于零时不计算比例。</p>
  <p className="help">若希望盈亏随价格变化，请在持仓编辑中填写成本；恢复自动后优先采用平台同步盈亏，其他持仓按可用成本计算。</p>
  {row.pnl_manual&&<button className="secondary" disabled={busy} onClick={()=>save('auto')}>恢复自动盈亏</button>}
  {error&&<div className="notice danger" role="alert">{error}</div>}
 </div><div className="modal-actions"><button className="secondary" onClick={onClose}>取消</button><button className="primary" disabled={busy||amount.trim()===''||!Number.isFinite(Number(amount))} onClick={()=>save('amount')}><Check size={15}/>{busy?'保存中…':'保存盈亏'}</button></div></EditorDialog>;
}

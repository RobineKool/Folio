import {useState} from 'react';
import {Check} from 'lucide-react';
import {EditorDialog} from './CustomTags';
import type {Row} from './main';

export function QuickCostModal({row,api,onClose,onDone}:{row:Row;api:(path:string,body?:unknown)=>Promise<any>;onClose:()=>void;onDone:()=>void}){
 const foreign=!!row.cost_currency&&row.cost_currency!==row.currency;
 const [mode,setMode]=useState(row.pnl_manual?.mode==='unit_cost'?'unit':'total'),[cost,setCost]=useState(foreign?'':row.pnl_manual?.mode==='unit_cost'?row.pnl_manual.amount:row.cost??''),[changed,setChanged]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function save(){setBusy(true);setError('');try{await api('/holdings/'+row.id+'/cost',{snapshot_id:row.snapshot_id,cost:cost===''?null:cost,cost_mode:mode});onDone()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 return <EditorDialog title={'修改成本 · '+row.symbol} onClose={onClose}><div className="modal-body"><p className="muted">{row.accountTag && row.accountTag+' · '+row.account+' · '}{row.name}</p><div className="quick-cost-summary"><div><span>当前持仓数量</span><strong>{row.quantity??'未知'}</strong></div><div><span>当前剩余总成本</span><strong>{row.cost??'—'} {row.cost_currency||row.currency}</strong></div></div><p className="quick-cost-source">{row.cost_note||'手动核对的当前持仓成本。'}{foreign&&` 当前自动成本以 ${row.cost_currency} 记录。本次手动修改需填写 ${row.currency} 成本，并会覆盖此持仓当前的自动成本。`}</p>
  <label className="field">成本录入方式<select value={mode} onChange={e=>{setMode(e.target.value);setCost('');setChanged(false)}}><option value="total">剩余持仓总成本</option><option value="unit" disabled={row.quantity===null}>单位持仓成本价</option></select></label><label className="field">{mode==='unit'?'单位成本价':'剩余持仓总成本'}（{row.currency}，含买入费用）<input autoFocus type="number" min="0" step="any" value={cost} onChange={e=>{setCost(e.target.value);setChanged(true)}} placeholder="未知请留空"/></label><p className="help">{mode==='unit'?`按当前数量 ${row.quantity} 换算总成本。`:'请填写当前剩余持仓的总成本。'}保存后按成本计算盈亏，并替换原有手动盈亏金额。成本价或总成本会跨同步保留；数量变化时提示核对。{changed&&cost===''?'本次留空会将成本设为未知。':''}</p>{error&&<div className="notice danger" role="alert">{error}</div>}</div><div className="modal-actions"><button className="secondary" onClick={onClose}>取消</button><button className="primary" disabled={busy||!changed} onClick={save}><Check size={15}/>{busy?'保存中…':'保存成本'}</button></div></EditorDialog>;
}

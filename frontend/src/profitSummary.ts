import {historicalProvider} from './legacySources.ts';
import type {Row} from './main';

export function platformProfitLabel(row:Pick<Row,'source'|'method'|'reported_returns'>){
 const provider=row.reported_returns?.provider?.trim();
 return (provider||historicalProvider(row.source,row.method))+'同步';
}

const finite=(value:string|null|undefined)=>value!=null&&Number.isFinite(Number(value));
export function profitSummary(rows:Row[]){
 const included=rows.filter(h=>!h.excluded&&!h.hidden_by_default&&h.category!=='cash'&&!h.symbol.startsWith('ROUNDING'));
 const known=included.filter(h=>finite(h.unrealized));
 const amount=known.reduce((sum,h)=>sum+Number(h.unrealized),0);
 const hasBasis=known.every(h=>finite(h.pnl_basis)&&Number(h.pnl_basis)>0);
 const basis=known.reduce((sum,h)=>sum+Number(h.pnl_basis||0),0);
 return {amount:known.length?amount:null,percent:known.length&&hasBasis&&basis>0?amount/basis*100:null,
  known:known.length,count:included.length,estimated:known.some(h=>h.pnl_rate_estimated),manual:known.some(h=>h.pnl_source?.startsWith('manual'))};
}

export const profitAmount=(value:string|number|null|undefined)=>value==null?'—':`${Number(value)>0?'+':''}${Number(value).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})}`;
export const profitTone=(value:string|number|null|undefined)=>value==null||Number(value)===0?'neutral':Number(value)>0?'positive':'negative';

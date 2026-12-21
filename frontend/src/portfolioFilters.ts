export type SmallFilter = {enabled:boolean;amount:string;currency:string};
export const toggleTagFilter=(current:string,clicked:string)=>current===clicked?'all':clicked;

/** Reconciliation records remain in the API but never enter ordinary holdings/export. */
export function mainHoldings<T extends {hidden_by_default?:boolean}>(rows:T[]):T[]{
 return rows.filter(row=>!row.hidden_by_default);
}
type FilterRow = {id:string;instrument_id?:string;symbol:string;row_kind?:'asset'|'adjustment';excluded?:boolean;threshold_values?:Record<string,string|null>};

/** Apply the threshold to complete cross-platform positions, never partial sums. */
export function smallHoldingIds(rows:FilterRow[], filter:SmallFilter):Set<string>{
 const hidden=new Set<string>(),limit=Number(filter.amount);
 if(!filter.enabled||!Number.isFinite(limit)||limit<=0)return hidden;
 const groups=new Map<string,{ids:string[];sum:number;complete:boolean}>();
 for(const row of rows){
  if(row.excluded||row.row_kind==='adjustment')continue;
  const key=row.instrument_id||row.id,group=groups.get(key)||{ids:[],sum:0,complete:true};
  const value=row.threshold_values?.[filter.currency];
  if(value===null||value===undefined||!Number.isFinite(Number(value)))group.complete=false;
  else group.sum+=Number(value);
  group.ids.push(row.id);groups.set(key,group);
 }
 for(const group of groups.values())if(group.complete&&group.sum+Number.EPSILON*Math.max(1,group.sum)<limit)for(const id of group.ids)hidden.add(id);
 return hidden;
}

export function loadSmallFilter():SmallFilter{
 try{const raw=JSON.parse(localStorage.getItem('folio-small-filter')||'{}');
  return {enabled:raw.enabled===true,amount:/^\d+(\.\d{0,2})?$/.test(raw.amount)?raw.amount:'100',currency:['CNY','USD','HKD','SGD'].includes(raw.currency)?raw.currency:'CNY'};
 }catch{return {enabled:false,amount:'100',currency:'CNY'}}
}

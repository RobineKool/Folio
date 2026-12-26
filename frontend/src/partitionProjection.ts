import type {Row} from './main';

// Keep account identity in the key even when two accounts use the same titles.
export function partitionChoices(rows:Row[]) {
  const parts=new Map<string,Row>();
  for(const row of rows)if(row.partition_key && row.partition_name)parts.set(row.partition_key,row);
  const multiple=new Set([...parts.values()].map(row=>row.account_id)).size>1;
  return [...parts].map(([key,row])=>({
    key, label:multiple ? [row.accountTag,row.account,row.partition_name].filter(Boolean).join(' · ') : row.partition_name!
  }));
}

// The server has already checked the account identity and summed exact decimal strings.
// Only use a total when all its members are present. Keep original IDs for edits.
export function partitionRows(rows:Row[], key?:string|null):Row[] {
  if(key)return rows.filter(h=>h.partition_key===key);
  const byId=new Map(rows.map(h=>[h.id,h]));
  const consumed=new Set<string>();
  const aggregates=new Map<string,Row>();
  for(const h of rows){
    const total=h.partition_total;
    if(!total || !total.partition_members.every(id=>byId.has(id)))continue;
    const parts=total.partition_members.map(id=>byId.get(id)!);
    parts.forEach(part=>consumed.add(part.id));
    aggregates.set(h.id,{...h,...total,partition_key:undefined,partition_name:undefined,partition_total:undefined,partition_parts:parts});
  }
  return rows.flatMap(h=>aggregates.get(h.id)??(consumed.has(h.id)?[]:h));
}

export const partitionParts=(h:Row)=>h.partition_parts||[h];

// Multiple physical balances can describe a single logical account partition.
export function partitionCount(sources: {id:string;partition_key?:string}[], rows:Row[]) {
  const groups = new Map(rows.filter(row=>row.partition_key).map(row=>[row.snapshot_id, row.partition_key]));
  return new Set(sources.map(source=>source.partition_key ?? groups.get(source.id) ?? source.id)).size;
}

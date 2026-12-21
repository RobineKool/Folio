/** Drag selections keep snapshot revisions so a sync cannot change their scope. */
export type AssetRef = {id:string;snapshot_id:string};
export type AssetSelection = {label:string;holdings:AssetRef[]};
export type SelectableAsset = AssetRef & {symbol:string;row_kind?:'asset'|'adjustment';hidden_by_default?:boolean};

export function selectDraggedAssets(label:string, rows:SelectableAsset[]):AssetSelection {
  const unique=new Map<string,AssetRef>();
  for(const row of rows){
    if(row.hidden_by_default||row.row_kind==='adjustment'||!row.id||!row.snapshot_id)continue;
    unique.set(row.id,{id:row.id,snapshot_id:row.snapshot_id});
  }
  return {label,holdings:[...unique.values()]};
}

export function selectionIsCurrent(selection:AssetSelection, current:AssetRef[]):boolean {
  const revisions=new Map(current.map(row=>[row.id,row.snapshot_id]));
  return selection.holdings.length>0&&selection.holdings.every(row=>revisions.get(row.id)===row.snapshot_id);
}

export type SyncDataScope = {scope:string;label:string;cost:string;pnl:string;notes:string[]};
export function syncDataScopes(manifest:any,method:string,scopes:string[]):SyncDataScope[]{
 const declared=manifest?.methods?.[method]?.sync_data;
 const fallback=manifest?.methods?.[method]&&!Array.isArray(declared)?'restart_required':'unknown';
 return scopes.map(scope=>declared?.find((s:SyncDataScope)=>s.scope===scope)||{scope,label:manifest?.scopes?.[scope]?.label||scope,cost:fallback,pnl:fallback,notes:[]});
}
export function syncScheduleText(schedule:any){
 return schedule?.mode==='interval'?`每 ${schedule.minutes} 分钟`:schedule?.mode==='daily'?`每日 ${(schedule.times||[]).join('、')}`:'仅手动';
}

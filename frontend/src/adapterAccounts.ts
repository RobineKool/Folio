import {syncDataScopes} from './syncData.ts';
export type AdapterApi=(path:string,body?:unknown,method?:string)=>Promise<any>;
export function disconnectPath(connection:{id:string;protocol_version:number}){
 if(connection.protocol_version!==3)throw new Error('只支持协议 3 的连接。');
 return '/connectors/connections/'+encodeURIComponent(connection.id)+'/disconnect';
}
export function connectionDisplayName(c:any,manifest:any,account:any){
 const method=manifest?.methods?.[c.method]?.label||c.method;
 const ranges=(c.scopes||[]).map((scope:string)=>manifest?.scopes?.[scope]?.label||scope).join('、');
 return (c.task_removed?'任务已变更 · 请重新配置 · ':'')+(account?.name||'账户')+' · '+method+(ranges?' · '+ranges:'');
}
export function adapterTasks(connections:any[],catalog:any,accounts:any[],platforms:any[]=[]){
 return connections.filter(c=>c.protocol_version===3&&!c.task_removed&&(c.verified||c.state?.last_success)&&catalog.installed.some((p:any)=>p.id===c.adapter_id&&p.enabled&&!p.missing&&!p.uninstalled)).map(c=>{
  const platformId=c.adapter_id,account=accounts.find(a=>a.id===c.account_id);
  const adapter=catalog.installed.find((p:any)=>p.id===c.adapter_id);
  return {id:'connector:'+c.id,name:connectionDisplayName(c,adapter.manifest,account),configured:!!c.verified,running:c.running,
   config:{schedule:c.schedule},state:c.state||{},adapterConnection:c,adapterId:c.adapter_id,platformId,
   syncData:syncDataScopes(adapter.manifest,c.method,c.scopes||[]),
   platformName:platforms.find(p=>p.id===platformId)?.name||adapter.manifest.name};
 });
}
export function groupAccounts(accounts:any[],platforms:any[]){
 const groups=new Map<string,{id:string;name:string;accounts:any[]}>();
 for(const account of accounts){const id=account.platform_id;if(!groups.has(id))groups.set(id,{id,name:platforms.find(p=>p.id===id)?.name||id,accounts:[]});groups.get(id)!.accounts.push(account)}
 return [...groups.values()];
}

import {syncDataScopes} from './syncData.ts';
export type AdapterApi=(path:string,body?:unknown,method?:string)=>Promise<any>;
export type TaskReadiness={ready:boolean;reason:string|null;badge:string;nextRunLabel:string;actionLabel:string;message:string};
export function disconnectPath(connection:{id:string;protocol_version:number}){
 if(connection.protocol_version!==3)throw new Error('只支持协议 3 的连接。');
 return '/connectors/connections/'+encodeURIComponent(connection.id)+'/disconnect';
}
export function connectionDisplayName(c:any,manifest:any,account:any){
 const method=manifest?.methods?.[c.method]?.label||c.method;
 const ranges=(c.scopes||[]).map((scope:string)=>manifest?.scopes?.[scope]?.label||scope).join('、');
 return (c.task_removed?'任务已变更 · 请重新配置 · ':'')+(account?.name||'账户')+' · '+method+(ranges?' · '+ranges:'');
}
export function taskReadiness(connection:any):TaskReadiness{
 if(!connection||connection.protocol_version!==3)return {ready:true,reason:null,badge:'',nextRunLabel:'',actionLabel:'',message:''};
 const ready=connection.executable??connection.ready??connection.runtime_state?.executable??connection.runtime_state?.ready??true;
 if(ready)return {ready:true,reason:null,badge:'',nextRunLabel:'',actionLabel:'',message:''};
 const reason:string=connection.runtime_state?.reason||'not_ready';
 if(reason==='missing_mail_credentials')return {
  ready:false,reason,badge:'需重新授权',nextRunLabel:'已暂停（缺少邮箱授权）',actionLabel:'检查邮箱授权',
  message:'共用邮箱登录授权已失效或未配置，自动同步已暂停；请重新配置邮箱授权后再继续。',
 };
 if(reason==='mail_profile_changed')return {
  ready:false,reason,badge:'需重新授权',nextRunLabel:'已暂停（邮箱设置已变更）',actionLabel:'重新确认连接',
  message:'共用邮箱配置已变更，自动同步已暂停；请重新核对并确认此连接。',
 };
 if(reason==='missing_credentials')return {
  ready:false,reason,badge:'待配置凭证',nextRunLabel:'已暂停（缺少凭证）',actionLabel:'补充凭证',
  message:'此连接所需的 API 凭证尚未保存或已清除，同步已暂停；请重新填写凭证后再继续。',
 };
 if(reason==='missing_baseline')return {
  ready:false,reason,badge:'待确认基线',nextRunLabel:'已暂停（缺少基线）',actionLabel:'设置基线',
  message:'此连接缺少有效的持仓基线，同步已暂停；请先确认当前持仓基线。',
 };
 return {
  ready:false,reason,badge:'需重新授权',nextRunLabel:'已暂停（需重新授权）',actionLabel:'重新授权',
  message:'此连接当前未满足运行授权或前置条件，自动同步已暂停；请重新检查连接设置。',
 };
}
export function adapterTasks(connections:any[],catalog:any,accounts:any[],platforms:any[]=[]){
 return connections.filter(c=>c.protocol_version===3&&!c.task_removed&&(c.verified||c.state?.last_success)&&catalog.installed.some((p:any)=>p.id===c.adapter_id&&p.enabled&&!p.missing&&!p.uninstalled)).map(c=>{
  const platformId=c.adapter_id,account=accounts.find(a=>a.id===c.account_id);
  const adapter=catalog.installed.find((p:any)=>p.id===c.adapter_id);
  const readiness=taskReadiness(c);
  return {id:'connector:'+c.id,name:connectionDisplayName(c,adapter.manifest,account),configured:Boolean(c.verified&&readiness.ready),
   ready:readiness.ready,readinessReason:readiness.reason,running:c.running,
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

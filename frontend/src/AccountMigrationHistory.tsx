import {pendingScheduleText} from './ConnectorMigration';

function TaskHistory({history,accounts,platformId,manifest}:{history:any[];accounts:any[];platformId:string;manifest?:any}){
 return <ul>{history.map((entry:any,index:number)=>{
  const c=entry.connection;return <li key={c.id+':'+index}>{manifest?.methods?.[c.method]?.label||c.method} · {(c.scopes||[]).map((id:string)=>manifest?.scopes?.[id]?.label||id).join('、')}<br/>
   原账户：{c.migration_account_id?accounts.find(a=>a.id===c.migration_account_id&&a.platform_id===platformId)?.name||'原配置账户':'未指定'}<br/>
   原任务：{c.migration_source||c.id}<br/>原计划：{pendingScheduleText(c.pending_schedule)}
   {entry.last_success&&<><br/>最近成功：{new Date(entry.last_success).toLocaleString('zh-CN',{hour12:false})}</>}
   {entry.legacy_partition_id&&<><br/>原分区：{entry.legacy_partition_id}</>}
  </li>
 })}</ul>;
}

export function PlatformMigrationHistory({platform,accounts,manifest}:{platform:any;accounts:any[];manifest?:any}){
 const history=platform?.connector_migration_task_history||[];
 if(!history.length)return null;
 return <details className="account-migration-history"><summary>平台迁移记录</summary>
  <p>{history.length} 个旧全局任务未指定账户，仅保留原配置；不会自动运行。需要时请重新配置账户并完成授权及首次核对。</p>
  <TaskHistory history={history} accounts={accounts} platformId={platform.id} manifest={manifest}/>
 </details>;
}

export function AccountMigrationHistory({account,accounts,connections,manifest}:{account:any;accounts:any[];connections:any[];manifest?:any}){
 const target=account.connector_account_alias&&accounts.find(a=>a.id===account.connector_account_alias&&a.platform_id===account.platform_id);
 const associated=accounts.filter(a=>a.connector_account_alias===account.id&&a.platform_id===account.platform_id);
 const history=account.connector_migration_task_history||[];
 const targets=account.connector_migration_targets||[];
 const links=connections.filter(c=>c.account_id===account.id&&c.migration_source);
 if(!target&&!associated.length&&!history.length&&!links.length&&!targets.length&&!account.connector_migration_history_only)return null;
 const scope=(c:any)=>(c.scopes||[]).map((id:string)=>manifest?.scopes?.[id]?.label||id).join('、');
 return <details className="account-migration-history"><summary>迁移记录</summary>
  {!!targets.length&&<><p>原账户和分区历史保留，各来源在下列账户重新授权并核对：</p><ul>{targets.map((entry:any,index:number)=><li key={entry.account_id+':'+index}>{entry.partitions.join('、')||'旧账户配置'} → {accounts.find(a=>a.id===entry.account_id&&a.platform_id===account.platform_id)?.name||'配置账户'}
   {entry.history_only&&<>；仅保留旧来源历史，不恢复任务或计入当前持仓</>}{entry.reference_missing&&<>；原凭证引用未记录</>}{entry.first_as_of&&<><br/>持仓时间：{new Date(entry.first_as_of).toLocaleString('zh-CN',{hour12:false})} 至 {new Date(entry.last_as_of).toLocaleString('zh-CN',{hour12:false})}</>}
  </li>)}</ul></>}
  {account.connector_migration_history_only&&<p>此记录保留较早来源的历史归属，不代表该来源当前仍有这些持仓；需要读取时请重新配置并核对。</p>}
  {account.connector_migration_unknown_history&&<p>原记录没有凭证引用；历史归属由迁移时的人工选择确认，不是源站身份证明。</p>}
  {target&&<p>历史账户保留，当前同步在“{target.name}”配置。此关联不代表已经完成真实账户核对。</p>}
  {!!associated.length&&<><p>以下历史账户共用此配置账户，原持仓及人工设置保留：</p><ul>{associated.map(a=><li key={a.id}>{a.name}</li>)}</ul></>}
  {!!links.length&&<><p>迁移后保留的连接：</p><ul>{links.map(c=><li key={c.id}>{manifest?.methods?.[c.method]?.label||c.method} · {scope(c)}<br/>{c.verified?'已完成新连接核对':'尚需重新授权并核对'}{c.pending_schedule&&<>；原计划：{pendingScheduleText(c.pending_schedule)}</>}</li>)}</ul></>}
  {!!history.length&&<><p>{history.length} 个未采用的旧任务配置仅留作历史，不会自动运行，也不含可执行授权。</p><TaskHistory history={history} accounts={accounts} platformId={account.platform_id} manifest={manifest}/></>}
 </details>;
}

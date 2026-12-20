import {ChevronRight,Clock3,UserRound} from 'lucide-react';
import {groupAccounts,platformForAdapter,type AdapterApi} from './adapterAccounts';
import {useEmptyAccountRemoval} from './EmptyAccountRemoval';
import {AccountMigrationHistory,PlatformMigrationHistory} from './AccountMigrationHistory';

export function AccountManager({accounts,platforms,catalog,connections,onConfigure,api,onChange=()=>{}}:{accounts:any[];platforms:any[];catalog:any;connections:any[];onConfigure:(adapter:string,account?:string,connection?:string)=>void;api?:AdapterApi;onChange?:()=>void|Promise<void>}){
 const removal=useEmptyAccountRemoval(accounts,connections,api,onChange);
 return <section className="panel account-manager"><div className="section-head"><div><h2>账户管理</h2><p>按平台查看已创建和已导入的账户；悬停或聚焦账户可查看最近成功同步时间。</p></div><span>{accounts.length} 个账户</span>{removal.toolbar}</div><div className="connection-body">{removal.feedback}
 {!accounts.length&&<p>尚未创建或导入账户。安装平台后，点击“配置账户”按步骤完成。</p>}
 {groupAccounts(accounts,platforms).map(group=>{
  const adapter=catalog.installed.find((p:any)=>p.manifest?.protocol_version===3&&p.id===group.id&&p.enabled&&!p.missing&&!p.uninstalled);
  const record=catalog.installed.find((p:any)=>p.id===group.id);
  const retired=catalog.installed.some((p:any)=>p.execution_retired&&platformForAdapter(p.id)===group.id);
  return <section key={group.id} className="account-platform" aria-label={group.name}><h3>{group.name}</h3><PlatformMigrationHistory platform={platforms.find(p=>p.id===group.id)} accounts={accounts} manifest={record?.manifest}/><div className="account-grid">{group.accounts.map(account=>{
   const links=connections.filter(c=>c.account_id===account.id),synced=account.last_synced_at;
   const time=synced?new Date(synced).toLocaleString('zh-CN',{hour12:false}):'尚未成功同步';
   return <article key={account.id} className="account-tile" {...removal.bindings(account)} tabIndex={0} title={'最近成功同步：'+time}>
    <div className="account-tile-title">{removal.grip(account)}<UserRound size={19}/><strong>{account.name}</strong><span className="status">{account.has_imports?'已导入':'尚未导入'}</span></div>
    <p className="help">{(account.partition_names?.length?account.partition_names:[...new Set(account.partitions.map((id:string)=>account.partition_labels?.[id]||record?.manifest?.scopes?.[id]?.label||id))]).join(' · ')}{links.length>0?` · ${links.length} 个连接`:''}</p>
    <p className="account-last-sync"><Clock3 size={14}/><span>最近成功同步：{time}</span></p>
    <AccountMigrationHistory account={account} accounts={accounts} connections={connections} manifest={record?.manifest}/>
    {account.connector_migration_targets?.length?<p className="help">此账户保留原分区历史，请在迁移记录列出的配置账户同步。</p>:adapter?<button className="text-button" onClick={()=>onConfigure(adapter.id,account.id)}>配置账户<ChevronRight size={15}/></button>:<p className="help">{retired?'此账户使用旧版连接；请升级适配包后重新授权并核对，原历史保留。':group.id==='manual'?'手动导入账户，无自动同步。':'安装并启用对应适配包后可配置同步。'}</p>}
   </article>;
  })}</div></section>;
 })}{platforms.filter(p=>p.connector_migration_task_history?.length&&!accounts.some(a=>a.platform_id===p.id)).map(p=><section key={p.id} className="account-platform" aria-label={p.name}><h3>{p.name}</h3><PlatformMigrationHistory platform={p} accounts={accounts} manifest={catalog.installed.find((record:any)=>record.id===p.id)?.manifest}/></section>)}</div>{removal.overlay}</section>;
}

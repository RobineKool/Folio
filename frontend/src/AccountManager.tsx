import {AccountScopes} from './AccountScopes';
import {ChevronRight,Clock3,UserRound} from 'lucide-react';
import {groupAccounts,type AdapterApi} from './adapterAccounts';
import {useEmptyAccountRemoval} from './EmptyAccountRemoval';

export function AccountManager({accounts,platforms,catalog,connections,onConfigure,api,onChange=()=>{}}:{accounts:any[];platforms:any[];catalog:any;connections:any[];onConfigure:(adapter:string,account?:string,connection?:string)=>void;api?:AdapterApi;onChange?:()=>void|Promise<void>}){
 const removal=useEmptyAccountRemoval(accounts,connections,api,onChange);
 return <section className="panel account-manager"><div className="section-head"><div><h2>账户管理</h2><p>按平台查看已创建和已导入的账户；悬停或聚焦账户可查看最近成功同步时间。</p></div><span>{accounts.length} 个账户</span>{removal.toolbar}</div><div className="connection-body">{removal.feedback}
 {!accounts.length&&<p>尚未创建或导入账户。安装平台后，点击“配置账户”按步骤完成。</p>}
 {groupAccounts(accounts,platforms).map(group=>{
  const adapter=catalog.installed.find((p:any)=>p.manifest?.protocol_version===3&&p.id===group.id&&p.enabled&&!p.missing&&!p.uninstalled);
  const record=catalog.installed.find((p:any)=>p.id===group.id);
  return <section key={group.id} className="account-platform" aria-label={group.name}><h3>{group.name}</h3><div className="account-grid">{group.accounts.map(account=>{
   const links=connections.filter(c=>c.account_id===account.id),synced=account.last_synced_at;
   const time=synced?new Date(synced).toLocaleString('zh-CN',{hour12:false}):'尚未成功同步';
   return <article key={account.id} className="account-tile" {...removal.bindings(account)} tabIndex={0} title={'最近成功同步：'+time}>
    <div className="account-tile-title">{removal.grip(account)}<UserRound size={19}/><strong>{account.name}</strong><span className="status">{account.has_imports?'已导入':'尚未导入'}</span></div>
    <AccountScopes account={account} manifest={record?.manifest} classic/>
    {links.length>0&&<p className="help">{links.length} 个连接</p>}
    <p className="account-last-sync"><Clock3 size={14}/><span>最近成功同步：{time}</span></p>
    {adapter?<button className="text-button" onClick={()=>onConfigure(adapter.id,account.id)}>配置账户<ChevronRight size={15}/></button>:<p className="help">{group.id==='manual'?'手动导入账户，无自动同步。':'安装并启用对应适配包后可配置同步。'}</p>}
   </article>;
  })}</div></section>;
 })}</div>{removal.overlay}</section>;
}

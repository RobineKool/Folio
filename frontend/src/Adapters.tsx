import {Modal} from './Modal';
import {useEffect,useRef,useState} from 'react';
import {RefreshCw,ShieldCheck} from 'lucide-react';
import {ImportSource} from './ImportSource';
import {PlatformManager} from './PlatformManager';
import './adapters.css';
import {LegacyPolicyArchive,PolicyDetails} from './LegacyPolicyArchive';
import {AccountWizard} from './AccountWizard';
import {AccountManager} from './AccountManager';
import {SoftwareCompatibility} from './SoftwareCompatibility';
import {ConnectorPermissions} from './ConnectorPermissions';
import {ConnectorMigration,migrationReviewPending,migrationChoicesAfterChange} from './ConnectorMigration';

type Api=(path:string,body?:unknown,method?:string)=>Promise<any>;
type Account={id:string;name:string;platform_id:string;partitions:string[]};
export function Adapters({api,onChange}:{api:Api;onChange:()=>void}){
 const [catalog,setCatalog]=useState<any>({bundled:[],installed:[]}),[accounts,setAccounts]=useState<Account[]>([]),[connections,setConnections]=useState<any[]>([]),[policies,setPolicies]=useState<any[]>([]);
 const [error,setError]=useState(''),[message,setMessage]=useState(''),[busy,setBusy]=useState(false),[preview,setPreview]=useState<any>(null),[approved,setApproved]=useState(false),[renewTrust,setRenewTrust]=useState(false),[updates,setUpdates]=useState<any[]>([]);
 const [configuring,setConfiguring]=useState<{adapter:string;account?:string;connection?:string}|null>(null);
 const [migrateLegacy,setMigrateLegacy]=useState(false);
 const [migrationChoices,setMigrationChoices]=useState<Record<string,string>>({});
 const [platforms,setPlatforms]=useState<any[]>([]);
 const [installedFocus,setInstalledFocus]=useState<{id:string;stamp:number}|null>(null);
 const selected=catalog.installed.find((p:any)=>p.id===configuring?.adapter&&p.enabled&&!p.missing);
 async function load(){const [c,a,connections,p,policies]=await Promise.all([api('/adapters'),api('/accounts'),api('/connections/adapters'),api('/platforms'),api('/adapters/policies')]);setCatalog(c);setAccounts(a);setConnections(connections);setPlatforms(p.platforms);setPolicies(policies)}
 useEffect(()=>{void load().catch(e=>setError(e.message));const timer=setInterval(()=>void load().catch(()=>{}),5000);return()=>clearInterval(timer)},[]);
 const opener=useRef<HTMLElement|null>(null);
 async function work(action:()=>Promise<void>){opener.current=document.activeElement as HTMLElement;setError('');setMessage('');setBusy(true);try{await action();await load();onChange()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 function showPreview(value:any){setPreview(value);setApproved(false);setRenewTrust(false);setMigrateLegacy(false);setMigrationChoices(Object.fromEntries((value.migration?.issues||[]).filter((issue:any)=>issue.selected).map((issue:any)=>[issue.id,issue.selected])))}
 async function reviewMigration(){showPreview(await api('/adapters/migration/resolve',{preview_id:preview.preview_id,choices:Object.fromEntries(Object.entries(migrationChoices).filter(([,value])=>value))}))}
 function choose(adapter:string,account?:string,connection?:string){opener.current=document.activeElement as HTMLElement;setError('');setMessage('');setConfiguring({adapter,account,connection})}
 async function checkUpdates(id:string){setUpdates([]);const result=await api('/adapters/'+id+'/updates',{});setUpdates(result.releases);setMessage(result.message||(result.releases.length?'发现新版，请检查后安装。':'此更新源暂未发布更高版本。'))}
 async function install(){await api('/adapters/install',{preview_id:preview.preview_id,digest:preview.digest,permissions:preview.permission_hash,renew_trust:renewTrust,migrate_legacy:migrateLegacy});setPreview(null);setUpdates([]);setMessage(preview.manifest.name+(preview.migration?' 已迁移，原计划暂停，请在“配置账户”中重新授权并核对。':' 已安装，可创建账户和连接。'));setInstalledFocus({id:preview.manifest.id,stamp:Date.now()})}
 async function inspectFile(file:File){const body=new FormData();body.append('file',file);return api('/adapters/inspect',body)}
 const permissions=preview?.permissions||[];
 return <div className="adapter-manager">
  <div className="notice"><ShieldCheck size={20}/><span>解析全部在本机进行。适配包通过主程序按授权范围读取数据，不能直接读取密钥、访问文件或联网。代理可在“连接与同步 → 连接设置 → 网络与代理”中设置。</span></div>
  {!preview&&!configuring&&error&&<div role="alert" className="notice danger">{error}</div>}
  <PlatformManager importControl={<ImportSource variant="tile" label="导入适配包" fileLabel="适配包文件" urlLabel="HTTPS 适配包地址" accept=".folio-adapter" placeholder="开发者发布的 .folio-adapter 地址" busy={busy} onFile={inspectFile} onUrl={url=>api('/adapters/inspect-url',{url})} onReady={(value,trigger)=>{opener.current=trigger;setError('');showPreview(value)}}/>} catalog={catalog} api={api} busy={busy} error={error} work={work} onConfigure={choose} onPreview={showPreview} message={!configuring?message:''} focus={installedFocus} onFocused={()=>setInstalledFocus(null)} onCleared={async()=>{await load();onChange();setMessage('本平台的账户、凭证及导入历史已清除，适配包仍保留。')}} permissions={value=><AdapterPermissionTable permissions={value}/>} updateControl={p=><AdapterUpdateControl adapter={p} busy={busy} onCheck={()=>work(()=>checkUpdates(p.id))} releases={updates.filter(r=>r.id===p.id)} onReview={r=>void work(async()=>showPreview(await (r.source==='bundled'?api('/adapters/official/'+r.id,{}):api('/adapters/inspect-url',{url:r.url,expected_digest:r.digest}))))}/>}>
  </PlatformManager>
  {preview&&<Modal returnFocus={opener.current} title={"确认安装 "+preview.manifest.name} wide busy={busy} className="adapter-dialog" onClose={()=>setPreview(null)}><div className="modal-body"><p>{preview.previous_version?`${preview.previous_version} → `:''}{preview.manifest.version} · {preview.manifest.author}</p>{error&&<div role="alert" className="notice danger">{error}</div>}<p>{preview.manifest.changes||preview.manifest.description}</p><p className="adapter-fingerprint">发布者指纹：{preview.publisher}</p><p className="help">签名验证来源连续性，不代表第三方内容已通过官方审核。</p>{preview.trust_changed&&<div className="notice warning">发布者或更新来源发生变化。旧授权和专用凭证将解除，连接需要重新核对。</div>}
    <SoftwareCompatibility value={preview.software_compatibility}/>
    <AdapterPermissionTable permissions={permissions}/>
    {preview.manifest.protocol_version===3&&<ConnectorPermissions manifest={preview.manifest}/>}
    <ConnectorMigration value={preview.migration} accepted={migrateLegacy} onAccept={setMigrateLegacy} choices={migrationChoices} onChoice={(key,value)=>{setMigrationChoices(current=>migrationChoicesAfterChange(preview.migration,current,key,value));setMigrateLegacy(false);setApproved(false)}} onReview={()=>work(reviewMigration)} busy={busy}/>
    {preview.previous_permissions?.length>0&&<details><summary>查看旧版权限，对照本次变更</summary>{preview.previous_permissions.map((p:any)=><p key={p.data}>{p.data}：{p.purpose}</p>)}</details>}
    {preview.manifest.api_policy&&<p>核验接口策略：{preview.manifest.api_policy} · 操作：{preview.manifest.operations.join('、')}</p>}
    {preview.policy&&<PolicyDetails record={preview.policy}/>}{preview.previous_policy&&preview.previous_policy.digest!==preview.policy?.digest&&<details><summary>对照原接口策略（访问目标和覆盖范围）</summary><PolicyDetails record={preview.previous_policy}/><p>策略发生变化，已有连接将停用并要求重新核对。</p></details>}
    {preview.destinations&&!preview.policy&&<details><summary>服务地址及核验依据</summary><p>{preview.destinations.origin}</p><p>{preview.destinations.read_only_basis}</p><pre>{JSON.stringify({auth:preview.destinations.auth,operations:preview.destinations.operations,endpoints:preview.destinations.endpoints},null,2)}</pre></details>}
    {preview.trust_changed&&<label className="checkbox"><input type="checkbox" checked={renewTrust} onChange={e=>setRenewTrust(e.target.checked)}/>我已核对新发布者和更新地址，同意解除旧授权并重新建立信任</label>}
    <label className="checkbox"><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>我已核对发布者和本次数据访问范围</label></div><div className="modal-actions"><button className="primary" disabled={busy||!approved||(preview.trust_changed&&!renewTrust)||(!!preview.migration&&!migrateLegacy)||migrationReviewPending(preview.migration,migrationChoices)} onClick={()=>work(install)}>确认安装此版本</button><button className="secondary" disabled={busy} onClick={()=>setPreview(null)}>取消</button></div></Modal>}
  <LegacyPolicyArchive records={policies}/>

  <p className="help">点击已安装平台的“配置账户”，按步骤完成账户、范围、凭证和首次核对。API 可直接查询预览，核对后开启计划。</p>
  {configuring&&selected&&<AccountWizard adapter={selected} initialAccount={configuring.account} initialConnection={configuring.connection} api={api} returnFocus={opener.current} onChange={()=>{void load();onChange()}} onCompleted={setMessage} onClose={()=>setConfiguring(null)}/>}
  <AccountManager accounts={accounts} platforms={platforms} catalog={catalog} connections={connections} onConfigure={choose} api={api} onChange={async()=>{await load();onChange()}}/>
 </div>
}

export function AdapterPermissionTable({permissions}:{permissions:any[]}){return (<div className="table-wrap"><table><thead><tr><th>数据范围</th><th>谁能读取</th><th>用途</th><th>接收方</th><th>必需与保存方式</th></tr></thead><tbody>{permissions.map((p:any)=><tr key={p.data}><td>{{document_text:'所选文档全文（可能含姓名、账号）',api_response:'本账户 API 响应',mail_credentials:'邮箱授权',pdf_password:'PDF 密码',api_credentials:'API 凭证'}[p.data as string]||p.data}</td><td>{p.reader==='host'?'仅主程序':'本机解析器'}</td><td>{p.purpose}</td><td>{p.recipient}</td><td>{p.required?"此方式必需":"仅加密 PDF 需要"} · {p.retention}</td></tr>)}</tbody></table></div>);}

export function AdapterUpdateControl({adapter,busy,onCheck,releases=[],onReview}:{adapter:any;busy:boolean;onCheck:()=>void;releases?:any[];onReview?:(release:any)=>void}){
 const versions=releases.map(r=><div className="adapter-update-release" key={r.digest}><strong>发现新版 {r.version}</strong><button className="secondary" disabled={busy||!onReview} aria-label={"检查更新版本 "+r.version} onClick={()=>onReview?.(r)}>检查此版本</button></div>);
 if(adapter.execution_retired)return adapter.bundled_upgrade?<div className="adapter-update"><button className="secondary" disabled={busy} onClick={onCheck}><RefreshCw size={14}/>检查随附新版</button><small>只检查本机新版；核对迁移和访问范围后才安装。</small>{versions}</div>:<p className="help">此版本的连接已停用。请通过“导入适配包”安装新版，再重新授权并核对。</p>;
 const channel=adapter.update_channel||(adapter.manifest.update_url?'online':adapter.official&&['org.folio.binance','org.folio.usmart','org.folio.licaitong'].includes(adapter.id)?'bundled':'manual');
 const manual=channel==='manual';
 const hint=manual?'未提供在线更新地址；请在“平台管理”导入新版文件。':channel==='bundled'?'随持仓簿发布；仅检查本机随附版本。':'检查开发者发布的签名更新源。';
 return <div className="adapter-update"><button className="secondary" disabled={busy||manual} aria-describedby={'update-hint-'+adapter.id} onClick={onCheck}><RefreshCw size={14}/>{manual?'仅文件更新':channel==='bundled'?'检查随附版本':'检查更新'}</button><small id={'update-hint-'+adapter.id}>{hint}</small>{versions}</div>
}

import {useEffect, useState, type ReactNode, type KeyboardEvent} from 'react';
import {ArrowDownToLine, ArrowUpRight, Check, ChevronRight, CircleHelp, Clock3, Database, FolderInput, Globe2, History, Landmark, Link2, LoaderCircle, LockKeyhole, Mail, RefreshCw, Settings2, ShieldCheck} from 'lucide-react';
import {Modal} from './Modal';
import {SoftwareUpdate} from './SoftwareUpdate';
import {MailboxConnection} from './MailboxConnection';
import {SecretCredentialField} from './SecretCredentialField';
import {MicrosoftConnect} from './MicrosoftConnect';
import {ApiNetwork} from './ApiNetwork';
import {MarketBar} from './PortfolioTools';
import {FileDropZone} from './FileDropZone';
import {ImportHistory} from './ImportHistory';
import './connections.css';
import {adapterTasks,connectionDisplayName,taskReadiness} from './adapterAccounts';
import {AccountWizard} from './AccountWizard';
import {SyncDataSummary,type SyncDataScope} from './SyncDataSummary';
import {useTaskDisposal,type TaskLink} from './TaskDisposal';

type Api = (path:string, body?:unknown, method?:string)=>Promise<any>;
type Schedule = {mode:string; minutes:number; times:string[]; timezone:string; catch_up:boolean};
export type Job = {syncData?:SyncDataScope[];adapterConnection?:any;adapterId?:string;platformId?:string;platformName?:string;id:string; name:string; configured:boolean; ready?:boolean; readinessReason?:string|null; running:boolean; config:{schedule:Schedule; mail_provider?:string; username?:string; host?:string; sender?:string; subject?:string; expected_account?:string}; state:{status?:string; message?:string; last_success?:string; next_run?:string; finished_at?:string}};
type SyncEvent = {id?:string;source:string;name?:string;version?:string;policy_version?:string;code?:string; at:string; status:string; message:string};
type Props = {
  state:{jobs:Job[]; events:SyncEvent[]; installed_adapters?:string[]; market:any; valuation:any};
  api:Api; csrfToken:string; sourceNames:Record<string,string>; notify:(message:string)=>void;
  refresh:()=>void; onAdapters:()=>void; onImport:()=>void;
};
const date = (value?:string|null)=>value?new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'—';
const sections = [
  {id:'tasks', label:'同步任务', icon:RefreshCw},
  {id:'settings', label:'连接设置', icon:Link2},
  {id:'history', label:'同步记录', icon:History},
  {id:'help', label:'备份与帮助', icon:CircleHelp},
] as const;
type Section = typeof sections[number]['id'];

function Empty({text}:{text:string}) {
  return <div className="empty"><Database size={25}/><p>{text}</p></div>;
}

export function SyncEventList({events,sourceNames}:{events:SyncEvent[];sourceNames:Record<string,string>}) {
 return <div className="sync-event-list">{events.map((event,index)=><article key={event.id||event.at+event.source+index}><div><span className={'status '+(event.status==='error'?'error':event.status==='success'?'success':'')}>{event.status==='error'?'失败':event.status==='success'?'成功':event.status==='cancelled'?(event.code==='CANCELLED'?'已取消':'已撤销'):'记录'}</span><strong>{event.name||sourceNames[event.source]||event.source}</strong><time dateTime={event.at}>{date(event.at)}</time></div>{(event.version||event.code)&&<small>{event.version&&<>适配包 {event.version} · {event.source}{event.policy_version&&` · 策略 ${event.policy_version}`}</>}{event.version&&event.code&&' · '}{event.code&&<>{event.code==='CANCELLED'?'状态码':'错误码'}：{event.code}</>}</small>}<p>{event.message}</p></article>)}</div>;
}

export function JobCard({job,pending,onSync,onSettings,onConnect,grip}:{job:Job;pending?:boolean;onSync:()=>void;onSettings:()=>void;onConnect:()=>void;grip?:ReactNode}) {
  const running=job.running||pending;
  const desktop=job.adapterConnection?.kind==='desktop';
  const readiness=taskReadiness(job.adapterConnection);
  const blocked=!running&&!readiness.ready;
  const needsReview=job.adapterConnection?.protocol_version===3&&!job.configured;
  const schedule=job.config.schedule;
  const Icon=job.adapterConnection?.kind==='mail'?Mail:job.id==='fx'?Globe2:Landmark;
  const statusClass=running||job.state.status==='waiting'?'pending':(blocked||job.state.status==='error')?'error':job.configured?'success':'';
  const statusLabel=running?'同步中':blocked?readiness.badge:job.state.status==='waiting'?'等待前台':job.state.status==='error'?'需检查':needsReview?'待核对':(desktop||job.adapterConnection?.protocol_version===3)&&job.state.status==='success'?'同步成功':job.configured?'已就绪':'待配置';
  const nextRunText=blocked?readiness.nextRunLabel:needsReview?'等待核对':schedule.mode==='off'?'手动触发':date(job.state.next_run);
  return <article className={'sync-task'+((job.state.status==='error'||blocked)&&!running?' needs-attention':'')}>
    <div className="sync-task-heading">{grip}<span className="sync-task-icon"><Icon size={18}/></span><h3>{job.name}</h3><span className={'status '+statusClass}>{statusLabel}</span></div>
    <dl className="sync-task-facts">
      <div><dt>同步计划</dt><dd>{schedule.mode==='off'?'仅手动':schedule.mode==='interval'?`每 ${schedule.minutes} 分钟`:`每日 ${schedule.times.join('、')}`}{schedule.mode==='daily'&&<small>{schedule.timezone}</small>}</dd></div>
      <div><dt>最近成功</dt><dd>{job.state.last_success?date(job.state.last_success):'尚未同步'}</dd></div>
      <div><dt>下次执行</dt><dd>{nextRunText}</dd></div>
    </dl>
    <SyncDataSummary items={job.syncData||[]} compact/>
    <div className="sync-task-feedback" role="status" aria-live="polite">{running&&job.state.status!=='running'?<p>正在准备同步…</p>:blocked?<p className="negative">{readiness.message}</p>:job.state.message?<p className={job.state.status==='error'?'negative':''}>{job.state.message}</p>:<p>{job.configured?(desktop?'可手动显示应用并同步，核对预览后保存。':'可立即同步，核对结果后再开启自动计划。'):'完成连接配置后，即可同步此来源。'}</p>}{desktop&&!running&&job.state.finished_at&&<small>本次结束：{date(job.state.finished_at)}</small>}</div>
    {desktop&&<p className="help">桌面来源仅支持手动同步。读取时会显示应用并提示进度与结果，请保持目标应用在前台。</p>}
    <div className="sync-task-actions">
      <button className="text-button" aria-label={'设置 '+job.name} onClick={onSettings}><Settings2 size={15}/>{needsReview?'检查连接':job.adapterConnection?.kind==='mail'?'邮件规则与计划':'设置计划'}</button>
      {job.configured?<button className="secondary" onClick={onSync} disabled={running} aria-label={(desktop?'显示应用并同步 ':'立即同步 ')+job.name}>{running?<LoaderCircle size={15} className="spin"/>:<RefreshCw size={15}/>} {running?'同步中…':desktop?'显示应用并同步':'立即同步'}</button>:<button className="secondary" onClick={onConnect} disabled={running}>{blocked?readiness.actionLabel:needsReview?'继续核对':'去配置'} <ChevronRight size={15}/></button>}
    </div>
  </article>;
}

function SettingCard({icon:Icon,title,status,description,children,action,onClick,disabled=false}:{icon:typeof Mail;title:string;status?:string;description:string;children?:ReactNode;action:string;onClick:()=>void;disabled?:boolean}) {
  return <article className="connection-setting-card"><div className="connection-setting-title"><span className="sync-task-icon"><Icon size={20}/></span><h3>{title}</h3>{status&&<span className="status">{status}</span>}</div><p>{description}</p>{children}<button className="secondary" onClick={onClick} disabled={disabled}>{action}<ChevronRight size={15}/></button></article>;
}

export function Connections({state,api,csrfToken,sourceNames,notify,refresh,onAdapters,onImport}:Props) {
  const [section,setSection]=useState<Section>('tasks');
  const [data,setData]=useState<any>(null),[loadError,setLoadError]=useState('');
  const [selected,setSelected]=useState<Job|null>(null);
  const [dialog,setDialog]=useState<'mail'|'network'|null>(null);
  const [pending,setPending]=useState<string[]>([]),[startupBusy,setStartupBusy]=useState(false);
  const [eventFilter,setEventFilter]=useState('all');
  const [adapterData,setAdapterData]=useState<any>({catalog:{installed:[]},accounts:[],connections:[],platforms:[]});
  const [editing,setEditing]=useState<any>(null);
  async function load(){try{const [data,catalog,accounts,connections,platforms]=await Promise.all([api('/connections'),api('/adapters'),api('/accounts'),api('/connectors/connections'),api('/platforms')]);setData(data);setAdapterData({catalog,accounts,connections,platforms:platforms.platforms});setLoadError('')}catch(e){setLoadError((e as Error).message)}}
  useEffect(()=>{void load();const timer=setInterval(()=>void load(),5000);return()=>clearInterval(timer)},[state.installed_adapters?.join(',')]);
  const changed=()=>{void load();refresh()};
  const taskLinks:TaskLink[]=adapterData.connections.map((c:any)=>{
   const p=adapterData.catalog.installed.find((p:any)=>p.id===c.adapter_id),a=adapterData.accounts.find((a:any)=>a.id===c.account_id);
   return {id:c.id,connection:c,platform:p?.manifest.name||'适配包',name:connectionDisplayName(c,p?.manifest,a)};
  });
  const disposal=useTaskDisposal(taskLinks,api,async()=>{await load();refresh()},notify);
  const taskLink=(id?:string)=>taskLinks.find(link=>link.id===id)||(disposal.leaving&&disposal.leaving.id===id?disposal.leaving:undefined);
  // Keep the departing task in its slot even if polling observes the deletion early.
  const displayConnections=[...adapterData.connections];
  if(disposal.leaving&&!displayConnections.some((c:any)=>c.id===disposal.leaving!.id))displayConnections.splice(disposal.leavingIndex,0,disposal.leaving.connection);
  const tasks:Job[]=[...state.jobs.filter(j=>j.id==='fx'),...adapterTasks(displayConnections,adapterData.catalog,adapterData.accounts,adapterData.platforms)].filter(job=>!disposal.removed.includes(job.adapterConnection?.id));
  async function sync(id:string){
    if(id.startsWith('connector:')){setEditing({...tasks.find(j=>j.id===id),initialStep:3});return}
    if(id!=='fx')return;
    setPending(ids=>[...ids,id]);
    try{const result=await api('/sync/fx',{});notify(result.started?'已开始更新参考汇率，结果会自动显示':'参考汇率正在更新');refresh()}
    catch(e){notify((e as Error).message)}finally{setPending(ids=>ids.filter(value=>value!==id))}
  }
  async function autostart(enabled:boolean){setStartupBusy(true);try{await api('/settings/autostart',{enabled});await load();notify('Windows 登录启动设置已更新')}catch(e){notify((e as Error).message)}finally{setStartupBusy(false)}}
  function tabKey(event:KeyboardEvent<HTMLButtonElement>,index:number){
    let next=index;
    if(event.key==='ArrowRight')next=(index+1)%sections.length;
    else if(event.key==='ArrowLeft')next=(index+sections.length-1)%sections.length;
    else if(event.key==='Home')next=0;
    else if(event.key==='End')next=sections.length-1;
    else return;
    event.preventDefault();setSection(sections[next].id);
    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  }
  const running=tasks.filter(j=>j.running).length;
  const errors=tasks.filter(j=>(j.state.status==='error'||!taskReadiness(j.adapterConnection).ready)&&!j.running).length;
  const scheduled=tasks.filter(j=>j.configured&&j.config.schedule.mode!=='off').length;
  const configured=tasks.filter(j=>j.configured).length;
  const platformOf=(j:Job)=>j.platformId||'other';
  const groups=[...new Set(tasks.map(platformOf))].map(id=>({id,title:adapterData.platforms.find((p:any)=>p.id===id)?.name||tasks.find(j=>j.platformId===id)?.platformName||'汇率与其他数据',
    description:id==='other'?'公共数据任务，独立设置计划。':'按账户和同步方式管理本平台的任务。',jobs:tasks.filter(j=>platformOf(j)===id)}));
  const events=state.events.slice(0,30).filter(event=>eventFilter==='all'||event.status==='error');
  const mailProvider=data?.mail_connection?.mail_provider;
  const mailCredential=mailProvider==='microsoft'?data?.microsoft?.connected:data?.credentials?.mail?.auth_code;
  return <div className="connections-workspace" ref={disposal.root}>
    <div className="sync-overview" aria-label="同步任务概况">
      <div><span><Check size={15}/>已配置任务</span><strong>{configured}<small> / {tasks.length}</small></strong></div>
      <div><span><Clock3 size={15}/>已开启计划</span><strong>{scheduled}<small> 项</small></strong></div>
      <div className={errors?'sync-overview-warning':''}><span><CircleHelp size={15}/>需要检查</span><strong>{errors}<small> 项</small></strong></div>
      <div><span><RefreshCw size={15}/>正在同步</span><strong>{running}<small> 项</small></strong></div>
    </div>
    <div className="connection-tabs" role="tablist" aria-label="连接与同步功能">
      {sections.map(({id,label,icon:Icon},index)=><button key={id} type="button" id={'connection-tab-'+id} role="tab" aria-selected={section===id} aria-controls={'connection-panel-'+id} tabIndex={section===id?0:-1} onClick={()=>setSection(id)} onKeyDown={event=>tabKey(event,index)}><Icon size={17}/>{label}</button>)}
    </div>
    {loadError&&<div className="notice danger" role="alert"><span>连接设置读取失败：{loadError}</span><button className="text-button" onClick={()=>void load()}>重试</button></div>}
    <div id={'connection-panel-'+section} role="tabpanel" aria-labelledby={'connection-tab-'+section} tabIndex={0} className="connection-tab-content">
      {section==='tasks'&&<>
        <div className="connection-section-intro"><div><h2>同步任务</h2><p>先查看状态，再按需同步；首次使用请先完成连接配置。</p></div><div className="task-toolbar">{disposal.toolbar}<button className="text-button" onClick={()=>setSection('settings')}>连接设置 <ArrowUpRight size={15}/></button></div></div>{disposal.feedback}
        <div className="connection-inline-note"><Clock3 size={16}/><span>自动计划需要本机后台运行。关闭浏览器后仍可同步，关机或休眠时暂停。</span></div>
        {groups.filter(group=>group.jobs.length>0).map(group=><section className="sync-task-group" key={group.id} aria-label={group.title}>
          <div className="sync-group-heading" data-task-layout><div><h3>{group.title}<span>{group.jobs.length} 项</span></h3><p>{group.description}</p></div></div>
          <div className="sync-task-grid">{group.jobs.map(job=><div key={job.id} data-task-id={job.id} data-task-layout className={'sync-task-shell'+(disposal.removing===job.adapterConnection?.id?' task-removing':'')} {...disposal.bindings(taskLink(job.adapterConnection?.id))}><JobCard grip={disposal.grip(taskLink(job.adapterConnection?.id))} job={job} pending={pending.includes(job.id)} onSync={()=>void sync(job.id)} onSettings={()=>job.adapterConnection&&!job.configured?setEditing({...job,initialStep:2}):setSelected(job)} onConnect={()=>job.adapterConnection?setEditing({...job,initialStep:taskReadiness(job.adapterConnection).ready?3:2}):setSection('settings')}/></div>)}</div>
        </section>)}
        {!tasks.length&&<Empty text="暂时没有同步任务，请先配置数据来源。"/>}
        <section className="sync-task-group" aria-label="行情与估值" data-task-layout><div className="sync-group-heading"><div><h3>行情与估值</h3><p>只更新价格与估值，持仓份额仍以最近一次同步或导入为准。</p></div></div><MarketBar status={state.market} valuation={state.valuation} api={api} onChange={refresh} notify={notify}/></section>
        <div className="connection-adapter-link" data-task-layout><div><strong>平台账户与同步</strong><p>新连接首次核对成功后加入任务；更新后的已有任务会保留，重新授权并核对后才能恢复同步。</p></div><button className="secondary" onClick={onAdapters}>管理平台与适配包 <ArrowUpRight size={15}/></button></div>
      </>}
      {section==='settings'&&<>
        <div className="connection-section-intro"><div><h2>连接设置</h2><p>每个账户在配置向导中管理凭证、授权和首次核对。共用邮箱、网络和后台启动设置集中在下方。</p></div></div>
        <ol className="connection-steps"><li><span>1</span><div><strong>配置连接</strong><p>保存凭证与收件方式</p></div></li><li><span>2</span><div><strong>手动同步并核对</strong><p>在向导中预览完整持仓</p></div></li><li><span>3</span><div><strong>开启自动计划</strong><p>在同步任务中设置执行时间</p></div></li></ol>
        <div className="connection-settings-grid">
          {adapterData.catalog.installed.some((p:any)=>p.enabled&&!p.missing&&p.manifest.protocol_version===3&&Object.values(p.manifest.methods||{}).some((m:any)=>m.kind==='mail'))&&<SettingCard icon={Mail} title="投资资料邮箱" status={data?(mailCredential?'授权已保存':'待配置授权'):'读取中…'} description="邮件连接共用收件邮箱和登录授权；附件密码、筛选规则及计划在各账户向导中设置。" action="管理共用邮箱" onClick={()=>setDialog('mail')} disabled={!data}><small>{data?.mail_connection?.username||'尚未设置投资收件邮箱'}</small></SettingCard>}
          <SettingCard icon={Link2} title="平台账户与连接" description="安装新版适配包后，选择账户、方式与范围，完成授权和首次核对。" action="管理平台与适配包" onClick={onAdapters}/>
          <SettingCard icon={Globe2} title="网络与代理" status={data?.api_network?.error?'需检查':undefined} description="API 适配包和行情查询共用；邮箱使用自身的连接设置。" action="设置网络" onClick={()=>setDialog('network')} disabled={!data}><small>{data?.api_network?.error||data?.api_network?.route||'正在读取网络路径…'}</small></SettingCard>
        </div>
        <section className="connection-runtime"><div><h3><Clock3 size={18}/>后台自动运行</h3><p>登录 Windows 后启动持仓簿后台。错过计划是否补跑，由每项任务的设置决定。</p></div><label className="checkbox"><input type="checkbox" checked={data?.autostart||false} disabled={!data||startupBusy} onChange={event=>void autostart(event.target.checked)}/>登录 Windows 时后台启动</label></section>
        <SoftwareUpdate api={api} classic/>
        <div className="connection-next"><button className="secondary" onClick={onImport}><FolderInput size={16}/>导入文件验证账户</button><button className="primary" onClick={()=>setSection('tasks')}>返回同步任务 <ArrowUpRight size={16}/></button></div>
      </>}
      {section==='history'&&<><section className="panel connection-history"><div className="section-head"><div><h2>最近同步记录</h2><p>展示最近 30 条中的{eventFilter==='errors'?'失败':'全部'}记录 · 当前 {events.length} 条</p></div><label className="connection-event-filter">显示<select aria-label="同步记录筛选" value={eventFilter} onChange={event=>setEventFilter(event.target.value)}><option value="all">全部记录</option><option value="errors">仅失败</option></select></label></div>
        {events.length?<SyncEventList events={events} sourceNames={sourceNames}/>:<Empty text={eventFilter==='errors'?'最近记录中没有失败的同步。':'首次同步后会在这里显示结果。'}/>}</section><ImportHistory api={api} refresh={changed} notify={notify} sourceNames={sourceNames}/></>}
      {section==='help'&&<>
        <BackupPanel api={api} csrfToken={csrfToken} notify={notify} refresh={refresh}/>
        <section className="panel connection-guides"><div className="section-head"><div><h2>设置与使用指南</h2><p>按需展开，查看配置步骤和同步范围。</p></div><CircleHelp size={20}/></div>
          <details><summary>首次使用：按什么顺序配置？</summary><ol><li>先在“平台与适配包”安装并启用对应的平台。</li><li>点击“配置账户”，依次完成账户、方式与范围、凭证和首次持仓核对。</li><li>确认保存后，在向导最后一步设置可选计划并完成配置。</li><li>后续在“同步任务”的本平台分组中管理；在“账户管理”查看最近成功同步时间。</li></ol><button className="text-button" onClick={onAdapters}>前往平台与适配包 <ArrowUpRight size={14}/></button></details>
          <details><summary>QQ 邮箱：如何设置自动转发？</summary><ol><li>在 QQ 邮箱网页版“设置 → 收信规则”创建过滤规则。</li><li>按各连接指定的发件人和主题分别建立规则，转发到独立的投资邮箱。</li><li>把规则放在会提前匹配的其他规则之前，保留主邮箱原信。</li><li>在投资邮箱确认自动转发的 PDF 完整，并以转发后实际 From 地址填写筛选。需要新证明时，请先在来源平台申请。</li></ol></details>
          <details><summary>各平台可以同步哪些数据？</summary><p>打开「平台与适配包」可核对每种方式的授权范围与兼容说明。首次同步请先核对账户和完整持仓。</p>
           {adapterData.catalog.installed.filter((a:any)=>a.enabled&&!a.missing&&!a.uninstalled&&a.manifest?.protocol_version===3).map((a:any)=><p key={a.id}><b>{a.manifest.name}</b> · {Object.values(a.manifest.scopes||{}).map((s:any)=>s.label).join('、')}</p>)}
           <p>普通手动 / CSV 录入无需适配包。</p><p>来源未提供的份额、净值或成本保持未知。自动成本另需完整证据和连续性核对，不能把同步成功当作成本已确认。</p></details>
          <details><summary>同步成功了，为什么持仓日期没有变化？</summary><p>同步成功代表本次检查完成。未收到新结单或资产证明时，持仓日期不会前进。更新行情只更新价格，不会更新份额；发生交易或申赎后，请同步或导入新的持仓记录。</p></details>
          <details><summary>关闭浏览器后还会自动同步吗？</summary><p>本机后台运行时会继续按计划同步；电脑关机、休眠或退出后台时暂停。恢复运行后是否补跑一次，由每项任务中的“错过的计划补跑一次”决定。</p></details>
        </section>
      </>}
    </div>
    {disposal.overlay}
    {selected?.id==='fx'&&<ScheduleModal api={api} job={selected} onClose={()=>setSelected(null)} onDone={()=>{setSelected(null);changed();notify('同步设置已保存')}}/>}
    {selected?.adapterConnection?.protocol_version===3&&<AccountWizard adapter={adapterData.catalog.installed.find((p:any)=>p.id===selected.adapterId)} initialAccount={selected.adapterConnection.account_id} initialConnection={selected.adapterConnection.id} initialStep={4} api={api} onChange={changed} onCompleted={notify} onClose={()=>setSelected(null)}/>}
    {editing&&adapterData.catalog.installed.find((p:any)=>p.id===editing.adapterId&&p.enabled&&!p.missing)&&<AccountWizard adapter={adapterData.catalog.installed.find((p:any)=>p.id===editing.adapterId)} initialAccount={editing.adapterConnection.account_id} initialConnection={editing.adapterConnection.id} initialStep={editing.initialStep} api={api} onChange={changed} onCompleted={notify} onClose={()=>setEditing(null)}/>}
    {dialog==='mail'&&data&&<MailboxModal data={data} api={api} onChange={changed} notify={notify} onClose={()=>setDialog(null)}/>}
    {dialog==='network'&&<Modal title="网络与代理" onClose={()=>setDialog(null)} className="connection-modal"><div className="modal-body"><ApiNetwork status={data?.api_network} api={api} onChange={changed}/></div><div className="modal-actions"><button className="secondary" onClick={()=>setDialog(null)}>关闭</button></div></Modal>}
  </div>;
}

function MailboxModal({data,api,onChange,notify,onClose}:{data:any;api:Api;onChange:()=>void;notify:(message:string)=>void;onClose:()=>void}) {
  const [authCode,setAuthCode]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [mailboxEditing,setMailboxEditing]=useState(false);
  const [editingAuth,setEditingAuth]=useState(false),[authSaved,setAuthSaved]=useState(!!data.credentials?.mail?.auth_code);
  useEffect(()=>{setAuthSaved(!!data.credentials?.mail?.auth_code)},[data.credentials?.mail?.auth_code]);
  async function save(){
    setBusy(true);setError('');
    try{if(!authCode.trim())throw Error('请填写邮箱授权码。');await api('/credentials/mail',{auth_code:authCode,mailbox:data.mail_connection});setAuthCode('');setAuthSaved(true);setEditingAuth(false);onChange();notify('邮箱授权已在本机加密保存')}
    catch(e){setError((e as Error).message)}finally{setBusy(false)}
  }
  async function clear(){
    if(!confirm('清除共用邮箱授权？邮件连接需要重新授权，已有持仓仍保留。'))return;
    setBusy(true);setError('');
    try{await api('/credentials/mail',undefined,'DELETE');setAuthCode('');setAuthSaved(false);setEditingAuth(false);onChange();notify('共用邮箱授权已清除')}
    catch(e){setError((e as Error).message)}finally{setBusy(false)}
  }
  return <Modal title="投资资料邮箱" onClose={onClose} busy={busy} className="connection-modal" wide>
    <div className="modal-body">
      <p className="help">邮件连接共用收件邮箱和登录授权。PDF 密码在各账户的配置向导中单独设置。</p>
      <MailboxConnection config={data.mail_connection} api={api} onEditingChange={setMailboxEditing} onChange={()=>{setAuthCode('');setEditingAuth(false);onChange()}} authentication={provider=><section className="connection-form-section"><h3><span>2</span>登录授权</h3>{provider==='microsoft'?<MicrosoftConnect status={data.microsoft} api={api} onChange={onChange}/>:<SecretCredentialField label="邮箱授权码" scope="共用投资邮箱；所有邮件同步连接共用，修改后需重新确认已有邮件连接。" saved={authSaved} editing={editingAuth} value={authCode} maxLength={300} description="请使用 IMAP 授权码或应用密码，服务商允许时也可用独立邮箱密码。保存后仅在本机加密保管，不读取邮件。" disabled={busy||mailboxEditing} onChange={setAuthCode} onEdit={()=>{setAuthCode('');setEditingAuth(true)}} onCancel={()=>{setAuthCode('');setEditingAuth(false);setError('')}} onSave={()=>void save()}/>}</section>}/>
      {error&&<div className="notice danger" role="alert">{error}</div>}
    </div>
    <div className="modal-actions connection-credential-actions"><button className="text-button" disabled={busy||mailboxEditing} onClick={()=>void clear()}>清除邮箱授权</button><button className="secondary" disabled={busy} onClick={onClose}>关闭</button></div>
  </Modal>;
}

function ScheduleModal({api,job,onClose,onDone}:{api:Api;job:Job;onClose:()=>void;onDone:()=>void}){
 const [config,setConfig]=useState(job.config),[times,setTimes]=useState(job.config.schedule.times.join(', ')),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const schedule=(k:string,v:any)=>setConfig(c=>({...c,schedule:{...c.schedule,[k]:v}}));
 async function save(){setBusy(true);try{await api('/connections/'+job.id,{...config,schedule:{...config.schedule,times:times.split(/[,，、]/).map(x=>x.trim()).filter(Boolean)}});onDone()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 return <Modal title={job.name+' · 设置'} onClose={onClose} busy={busy} className="connection-modal"><div className="modal-body">
 <div className="form-grid"><label>同步方式<select value={config.schedule.mode} onChange={e=>schedule('mode',e.target.value)}><option value="off">关闭 · 仅手动</option><option value="interval">固定间隔</option><option value="daily">每天固定时间</option></select></label><label>时区<select value={config.schedule.timezone} onChange={e=>schedule('timezone',e.target.value)}><option>Asia/Hong_Kong</option><option>Asia/Shanghai</option><option>Asia/Singapore</option><option>UTC</option><option>America/New_York</option></select></label></div>{config.schedule.mode==='interval'&&<label className="field">间隔分钟数（最低 5 分钟）<input type="number" min="5" max="10080" value={config.schedule.minutes} onChange={e=>schedule('minutes',Number(e.target.value))}/></label>}{config.schedule.mode==='daily'&&<label className="field">每天执行时间（24 小时制，多个用逗号分隔）<input value={times} onChange={e=>setTimes(e.target.value)} placeholder="09:00, 21:00"/></label>}<label className="checkbox"><input type="checkbox" checked={config.schedule.catch_up} onChange={e=>schedule('catch_up',e.target.checked)}/>电脑恢复运行后，对错过的计划补跑一次</label><p className="help">同一来源不会重叠执行。失败时保留上次成功数据，下一计划时间重试。</p>{error&&<div className="notice danger">{error}</div>}</div><div className="modal-actions"><button className="secondary" disabled={busy} onClick={onClose}>取消</button><button className="primary" disabled={busy} onClick={save}>保存设置</button></div></Modal>;
}

function BackupPanel({api,csrfToken,notify,refresh}:{api:Api;csrfToken:string;notify:(s:string)=>void;refresh:()=>void}){
 const [password,setPassword]=useState(''),[restorePassword,setRestorePassword]=useState(''),[file,setFile]=useState<File|null>(null),[busy,setBusy]=useState(false);
 async function backup(){setBusy(true);try{const r=await fetch('/api/backup/export',{method:'POST',headers:{'Content-Type':'application/json','X-Folio-Token':csrfToken},body:JSON.stringify({password})});if(!r.ok)throw new Error((await r.json()).detail);const url=URL.createObjectURL(await r.blob());const a=document.createElement('a');a.href=url;a.download=`持仓簿备份_${new Date().toISOString().slice(0,10)}.folio`;a.click();URL.revokeObjectURL(url);setPassword('');notify('加密备份已生成，请妥善保管备份密码')}catch(e){notify((e as Error).message)}finally{setBusy(false)}}
 async function restore(){if(!file)return;setBusy(true);try{const form=new FormData();form.append('file',file);form.append('password',restorePassword);const r=await api('/backup/restore',form);setRestorePassword('');setFile(null);refresh();notify(`已恢复 ${r.restored} 条记录，跳过 ${r.skipped} 条已有记录`)}catch(e){notify((e as Error).message)}finally{setBusy(false)}}
 return <>
  <section className="panel backup-panel"><div className="section-head"><div><h2>导出加密备份</h2><p>备份可迁移到其他 Windows 用户。API 密钥、微软令牌、邮箱授权码和 PDF 密码不包含在内。</p></div><LockKeyhole size={18}/></div>
   <div className="connection-body"><label className="field">设置备份密码（至少 12 个字符）<input type="password" autoComplete="new-password" value={password} disabled={busy} onChange={e=>setPassword(e.target.value)}/></label>
    <p className="help">请妥善保管密码，恢复时需要输入。持仓 CSV 为明文，仅用于导出明细。</p>
    <button className="secondary" disabled={busy||password.length<12} onClick={backup}><ArrowDownToLine size={16}/>导出加密备份</button></div>
  </section>
  <section className="panel backup-panel"><div className="section-head"><div><h2>从备份恢复</h2><p>合并恢复会保留已有记录，只导入尚不存在的记录。新增同步计划默认关闭。</p></div><FolderInput size={18}/></div>
   <div className="connection-body"><FileDropZone label="恢复文件" accept=".folio" maxBytes={12*1024*1024} file={file} disabled={busy} onChange={setFile} nextAction="合并恢复"/>
    <label className="field">原备份密码<input type="password" autoComplete="off" value={restorePassword} disabled={busy} onChange={e=>setRestorePassword(e.target.value)}/></label>
    <button className="secondary" disabled={busy||restorePassword.length<12||!file} onClick={restore}>合并恢复</button></div>
  </section>
 </>
}

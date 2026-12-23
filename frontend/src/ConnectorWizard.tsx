import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowRight,Check,LoaderCircle} from 'lucide-react';
import {Modal} from './Modal';
import {FileDropZone} from './FileDropZone';
import {MailboxConnection} from './MailboxConnection';
import {MicrosoftConnect} from './MicrosoftConnect';
import {ConnectionDeleteControl} from './ImportHistory';
import {ConnectorPermissions} from './ConnectorPermissions';
import {ConnectorPreview} from './ConnectorPreview';
import {ConnectorBaseline} from './ConnectorBaseline';
import {BrowserActionConsent,BrowserSessionOptions} from './BrowserSessionOptions';
import {ApiCredentialFields} from './ApiCredentialFields';
import {SecretCredentialField} from './SecretCredentialField';
import {SyncDataSummary,syncDataScopes} from './SyncDataSummary';
import {connectionDisplayName} from './adapterAccounts';
import {syncScheduleText} from './syncData.ts';
import {TaskPlanResult,WizardMilestone,type SetupMilestone} from './WizardMilestone';
import {configIssue,defaults,fileAccept,connectionStartStep,matchingConnections,credentialFields,defaultScopes,completionSchedule,scopeIssue,startingMethod,offeredMethods,configurationAccount,configurationAccounts,automaticSource} from './connectorConfig';
import type {AdapterApi} from './adapterAccounts';
import './account-wizard.css';

const accessError='请先确认本连接的数据访问范围。';
const titles=['选择账户','方式与范围','连接信息','首次核对','同步计划'];
export type WizardProps={adapter:any;initialAccount?:string;initialConnection?:string;initialMethod?:string;initialStep?:number;api:AdapterApi;onChange:()=>void;onClose:()=>void;onCompleted?:(message:string)=>void;returnFocus?:HTMLElement|null};
export function ConnectorWizard({adapter,initialAccount='',initialConnection='',initialMethod,initialStep=0,api,onChange,onClose,onCompleted,returnFocus}:WizardProps){
 const m=adapter.manifest,first=startingMethod(m,initialMethod);
 const [step,setStep]=useState(0),[busy,setBusy]=useState(false),[error,setError]=useState(''),[loaded,setLoaded]=useState(false);
 const [accounts,setAccounts]=useState<any[]>([]),[links,setLinks]=useState<any[]>([]),[account,setAccount]=useState(initialAccount),[name,setName]=useState('');
 const [connection,setConnection]=useState<any>(null),[method,setMethod]=useState(first),[scopes,setScopes]=useState<string[]>(defaultScopes(m.methods[first])),[config,setConfig]=useState<Record<string,any>>(defaults(m.methods[first].config));
 const [file,setFile]=useState<File|null>(null),[password,setPassword]=useState(''),[auth,setAuth]=useState(''),[mail,setMail]=useState<any>(null),[preview,setPreview]=useState<any>(null),[accepted,setAccepted]=useState(false),[frequency,setFrequency]=useState('off'),[progress,setProgress]=useState('');
 const [navigation,setNavigation]=useState(false),[reuseNotice,setReuseNotice]=useState('');
 const [setupNotice,setSetupNotice]=useState<SetupMilestone|null>(null);
 const [planNeedsReload,setPlanNeedsReload]=useState(false);
 const [restorePlan,setRestorePlan]=useState(false);
 const [apiCredentials,setApiCredentials]=useState<Record<string,string>>({}),[editingCredentials,setEditingCredentials]=useState(false);
 const [elapsed,setElapsed]=useState(0);
 const [mailboxEditing,setMailboxEditing]=useState(false);
 const [editingAuth,setEditingAuth]=useState(false),[editingPassword,setEditingPassword]=useState(false);
 const [approveQuotes,setApproveQuotes]=useState(false);
 const [browserActions,setBrowserActions]=useState(false),[saveBrowserSession,setSaveBrowserSession]=useState(false);
 const [baselineReady,setBaselineReady]=useState(false),[baselineBusy,setBaselineBusy]=useState(false);
 const selectedMethod=m.methods[method],selected=accounts.find(a=>a.id===account),stage=useRef<HTMLDivElement>(null),connectionRef=useRef('');
 const readingPreview=busy&&step===3&&!preview;
 const savingPreview=busy&&step===3&&!!preview;
 const taskName=connectionDisplayName({protocol_version:3,method,scopes},m,selected||{name:name.trim()||'账户'});
 function connectionSaved(){setSetupNotice({kind:'connection',title:connection?'已保存连接配置':'已创建连接',name:taskName,fresh:true,detail:(connection?.verified||connection?.state?.last_success?'原任务和持仓保留，需要重新核对本次配置。':'首次确认完整持仓后，这项连接才会成为可用的同步任务。')+'当前不会自动执行。'})}
 connectionRef.current=connection?.id||'';
 const selectableMethods=offeredMethods(m);
 const needsBaseline=!!selectedMethod.baseline&&scopes.includes(selectedMethod.baseline.scope);
 const apiFields=credentialFields(m,method,scopes);
 const storedFields=connection?.credentials?.api?credentialFields(m,method,connection.scopes):[];
 const savedApi=!!connection?.credentials?.api&&apiFields.length===storedFields.length&&apiFields.every(id=>storedFields.includes(id));
 const editingApi=apiFields.length>0&&(!savedApi||editingCredentials);
 const hasPdfPassword=['file','mail'].includes(selectedMethod.kind)&&selectedMethod.operations.some((id:string)=>m.operations[id].capability==='file.read_text'&&m.operations[id].spec.format==='pdf');
 const secretDraft=(selectedMethod.kind==='mail'&&(editingAuth||!!auth))||(hasPdfPassword&&(editingPassword||!!password));
 const consentInput=useRef<HTMLInputElement>(null),errorNotice=useRef<HTMLParagraphElement>(null);
 const accessConsent=<><label className="checkbox"><input ref={consentInput} type="checkbox" checked={accepted} aria-invalid={error===accessError||undefined} aria-describedby={error===accessError?'access-consent-error':undefined} onChange={e=>{setAccepted(e.target.checked);if(error===accessError)setError('')}}/>我已核对本连接的数据访问范围</label>
  {error===accessError&&<p id="access-consent-error" role="alert" className="notice danger">{error}</p>}</>;
 useEffect(()=>{setBaselineReady(false)},[connection?.id,connection?.revision,method,needsBaseline]);
 const needsNavigation=selectedMethod.operations.some((id:string)=>['desktop.invoke','desktop.navigate','desktop.scroll'].includes(m.operations[id].capability));
 const needsBrowserActions=selectedMethod.operations.some((id:string)=>['browser.invoke','browser.scroll'].includes(m.operations[id].capability));
 function resume(c:any){setSetupNotice(null);setPlanNeedsReload(false);setConnection(c||null);setReuseNotice('');setPreview(null);setAccepted(false);setNavigation(false);setBrowserActions(false);setSaveBrowserSession(false);setRestorePlan(false);setFile(null);setPassword('');setAuth('');setEditingAuth(false);setEditingPassword(false);setApiCredentials({});setEditingCredentials(false);setApproveQuotes(false);if(c){setAccount(c.account_id);setMethod(c.method);setScopes(c.scopes);setConfig({...defaults(m.methods[c.method].config),...c.config});setFrequency(c.schedule.mode==='off'?'off':String(c.schedule.minutes))}else{setMethod(first);setScopes(defaultScopes(m.methods[first]));setConfig(defaults(m.methods[first].config))}}
 async function reload(){const [a,c]=await Promise.all([api('/accounts'),api('/connectors/connections')]);setAccounts(a);setLinks(c.filter((v:any)=>!v.task_removed));onChange();return c.filter((v:any)=>!v.task_removed)}
 async function readMail(){setMail(await api('/connections'))}
 async function saveMailAuth(){if(!auth.trim())throw Error('请填写邮箱授权码。');await api('/credentials/mail',{auth_code:auth,mailbox:mail.mail_connection});await readMail();setAuth('');setEditingAuth(false)}
 function connectionConfiguration(){return {adapter_id:adapter.id,account_id:account,method,scopes,config,accepted_digest:adapter.active,accepted_permissions:adapter.permissions,expected_revision:connection?.revision||null}}
 async function savePdfPassword(){
   const issue=configIssue(selectedMethod.config,config);if(issue)throw Error(issue);
   const saved=await api('/connectors/connections'+(connection?'/'+connection.id:'')+'/pdf-password',{configuration:connectionConfiguration(),pdf_password:password});
   connectionSaved();
   setConnection((current:any)=>({...current,...saved}));setPassword('');setEditingPassword(false);setPreview(null);
   const c=await reload();setConnection(c.find((v:any)=>v.id===saved.id));
 }
 useEffect(()=>{let alive=true;void Promise.all([api('/accounts'),api('/connectors/connections'),api('/connections')]).then(([a,c,mail])=>{if(!alive)return;setAccounts(a);setAccount(configurationAccount(a,initialAccount));setLinks(c.filter((v:any)=>!v.task_removed));setMail(mail);const existing=c.find((v:any)=>!v.task_removed&&v.id===initialConnection);resume(existing);if(existing&&initialStep>0){setStep(connectionStartStep(existing,initialStep))}setLoaded(true)}).catch(e=>{if(alive)setError(e.message)});return()=>{alive=false;if(connectionRef.current)void api('/connectors/connections/'+connectionRef.current+'/cancel',{}).catch(()=>{})}},[]);
 useEffect(()=>{if(!readingPreview||!connection)return;let alive=true,polling=false;const timer=setInterval(()=>{if(polling)return;polling=true;void api('/connectors/connections/'+connection.id+'/progress').then(value=>{if(alive)setProgress(value.message||'')}).catch(()=>{}).finally(()=>{polling=false})},1000);return()=>{alive=false;clearInterval(timer)}},[readingPreview,connection?.id]);
 useEffect(()=>{setElapsed(0);if(!readingPreview)return;const started=Date.now();const timer=setInterval(()=>setElapsed(Math.floor((Date.now()-started)/1000)),1000);return()=>clearInterval(timer)},[readingPreview]);
 useLayoutEffect(()=>{
  const node=stage.current;
  node?.closest('.modal-body')?.scrollTo({top:0,behavior:'instant'});
  node?.querySelector<HTMLElement>('h3')?.focus({preventScroll:true});
 },[step]);
 async function work(fn:()=>Promise<void>){if(busy)return;setBusy(true);setError('');try{await fn()}catch(e){
   const message=(e as Error).message;setError(message);
   requestAnimationFrame(()=>{
    const target=message===accessError?consentInput.current:errorNotice.current;
    if(!target)return;
    target.focus({preventScroll:true});
    const reduceMotion=matchMedia('(prefers-reduced-motion: reduce)').matches||target.closest('.motion-paused');
    target.scrollIntoView({block:'center',behavior:reduceMotion?'instant':'smooth'});
   });
  }finally{setBusy(false);setProgress('')}}
 async function relogin(){await api('/connectors/connections/'+connection.id+'/logout-browser',{revision:connection.revision});setPreview(null);setSaveBrowserSession(false);const links=await reload();setConnection(links.find((c:any)=>c.id===connection.id))}
 async function saveInformation(advance:boolean){
   const issue=configIssue(selectedMethod.config,config);if(issue)throw Error(issue);
   if(!accepted)throw Error(accessError);
   if(needsNavigation&&!navigation)throw Error('请单独确认桌面自动导航权限。');
   if(needsBrowserActions&&!browserActions)throw Error('请单独确认已列出的网页控件操作。');
   if(selectedMethod.kind==='file'&&!file)throw Error('请选择本次导入的完整持仓文件。');
   if(selectedMethod.kind==='mail'){
    if(mailboxEditing)throw Error('请先保存共用邮箱，或取消修改后继续。');
    if(editingAuth||auth)throw Error('请先保存邮箱授权码，或取消修改后继续。');
    const current=await api('/connections');if(!current.mail_connection?.username||(current.mail_connection.mail_provider==='microsoft'?!current.microsoft?.connected:!current.credentials?.mail?.auth_code))throw Error('请先保存邮箱并完成授权。');
   }
   if(advance&&hasPdfPassword&&(editingPassword||password))throw Error('请先保存 PDF 密码，或取消修改后继续。');
   const fields=apiFields,hasNew=fields.some(id=>!!apiCredentials[id]);
   if(fields.length&&(hasNew||editingCredentials||!savedApi)&&fields.some(id=>!apiCredentials[id]))throw Error('请完整填写此连接所需的 API 凭证。');
   const saved=await api('/connectors/connections'+(connection?'/'+connection.id:''),{...connectionConfiguration(),desktop_navigation:needsNavigation&&navigation,browser_actions:needsBrowserActions&&browserActions});
   connectionSaved();
   setConnection((current:any)=>({...current,...saved}));
   if(fields.length&&hasNew){await api('/connectors/connections/'+saved.id+'/credentials',{api:Object.fromEntries(fields.map(id=>[id,apiCredentials[id]]))});setApiCredentials({});setEditingCredentials(false);setConnection((current:any)=>({...current,credentials:{...current?.credentials,api:true}}))}
   const c=await reload();setConnection(c.find((v:any)=>v.id===saved.id));setPreview(null);if(advance)setStep(3);else{stage.current?.querySelector<HTMLElement>('h3')?.focus({preventScroll:true});stage.current?.closest('.modal-body')?.scrollTo({top:0})}return;
  }
 async function refreshSavedPlan(){
  const connections=await reload();
  const saved=connections.find((c:any)=>c.id===connection.id);
  if(!saved)throw Error('找不到此同步任务。');
  setConnection(saved);
  setPlanNeedsReload(false);
  return saved;
 }
 async function next(){
  if(step===0){if(!account){const id=(await api('/accounts',{platform_id:adapter.id,name:name.trim()})).id;setAccount(id);setSetupNotice({kind:'account',title:'已创建本地账户',name:name.trim(),detail:'尚未创建同步连接或任务。',fresh:true});await reload()}setStep(1);return}
  if(step===1){
   if(!scopes.length)throw Error('请至少选择一个范围。');
   const issue=scopeIssue(selectedMethod,scopes);if(issue)throw Error(issue);
   if(!connection){
    const matches=matchingConnections(await reload(),adapter.id,account,method,scopes);
    if(matches.length>1)throw Error('此范围已有多个连接，请返回第一步选择要保留的连接；多余连接可在同步任务的垃圾桶中删除。');
    if(matches.length===1){resume(matches[0]);setReuseNotice('已找到此账户相同方式的连接，将继续配置已有连接，不会新建重复任务。')}
   }
   setStep(2);return;
  }
  if(step===2){await saveInformation(true);return}
  if(step===3){
   if(needsBaseline&&!preview&&!baselineReady)throw Error('请先确认此连接的完整持仓基线。');
   if(preview){
    const existingTask=!!(connection.verified||connection.state?.last_success);
    await api('/connectors/commit',{preview_id:preview.preview_id,approve_quotes:approveQuotes,save_browser_session:saveBrowserSession});
    let detail='本次持仓已保存。';
    try{
     const saved=await refreshSavedPlan();
     detail='本次持仓已保存；当前计划：'+syncScheduleText(saved.schedule)+'。更改计划需在本页选择后点击“完成配置”。';
    }catch(e){
     setPlanNeedsReload(true);
     throw Error('持仓已保存，暂时无法加载同步计划。'+(e as Error).message);
    }finally{
     setSetupNotice({kind:'task',title:existingTask?'已更新同步任务':'已创建同步任务',name:taskName,fresh:true,detail:detail+'可在“账户与同步”管理此任务。'});
     setPreview(null);setApproveQuotes(false);setSaveBrowserSession(false);setFile(null);setPassword('');
     setStep(4);
    }
    return;
   }
   let result;if(selectedMethod.kind==='file'){if(!file)throw Error('请返回上一步选择文件。');const form=new FormData();form.append('file',file);form.append('password',password);result=await api('/connectors/connections/'+connection.id+'/preview-file',form)}else result=await api('/connectors/connections/'+connection.id+'/preview',{});
   setPreview(result);setApproveQuotes(false);setSaveBrowserSession(false);return;
  }
  if(planNeedsReload){await refreshSavedPlan();return}
  const schedule=completionSchedule(connection,canSchedule,restorePlan,frequency);
  if(schedule)await api('/connectors/connections/'+connection.id+'/schedule',{revision:connection.revision,schedule});
  await reload();onCompleted?.('已完成配置：'+taskName+' · '+syncScheduleText(schedule||connection.schedule));onClose();
 }
 const browserNeedsSession=selectedMethod.kind==='browser'&&!!selectedMethod.browser.network.storage_origins?.length;
 const canSchedule=connection?.verified&&connection?.identity_kind==='stable'&&automaticSource(selectedMethod.kind)&&(!browserNeedsSession||connection.credentials?.browser)&&(!needsBaseline||connection.baseline?.valid);
 function nextButtonLabel(){
  if(step===2)return apiFields.length&&savedApi&&!editingCredentials?'继续首次核对':'保存并继续';
  if(step===3){
   if(savingPreview)return '正在保存并加载计划…';
   return preview?'确认完整持仓并保存':'查询并预览';
  }
  if(step===4)return planNeedsReload?'重新加载同步计划':'完成配置';
  return '下一步';
 }
 return <Modal title={m.name+' · 配置账户'} wide busy={busy||baselineBusy} className="account-wizard" returnFocus={returnFocus} onClose={onClose}>
  <ol className="wizard-progress" aria-label="配置步骤">{titles.map((title,i)=><li key={title} className={i<step?'done':i===step?'current':''} aria-current={i===step?'step':undefined}><span>{i<step?<Check size={14}/>:i+1}</span>{title}</li>)}</ol>
  <div className="modal-body"><fieldset className="wizard-fields" disabled={busy||baselineBusy}><div className="wizard-stage" ref={stage}>
   {step===4 ? <TaskPlanResult heading={titles[step]} value={setupNotice?.kind==='task' ? setupNotice : {
    kind:'task',title:'同步任务已就绪',name:taskName,detail:'可在“账户与同步”继续管理；当前计划：'+syncScheduleText(connection?.schedule)+'。'
   }}/> : <>
    <h3 tabIndex={-1}>{titles[step]}</h3>
    {setupNotice&&setupNotice.kind!=='task'&&<WizardMilestone key={setupNotice.kind+setupNotice.title+setupNotice.name} value={setupNotice}/>}
   </>}
   {step===0&&<><p className="help">选择已有真实账户，或创建一个本地名称。不同同步方式可以共用同一账户。</p><label className="field">账户（必填）<select value={account} onChange={e=>{setAccount(e.target.value);resume(null)}} disabled={busy}><option value="">创建新账户</option>{configurationAccounts(accounts,adapter.id).map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>{!account&&<label className="field">账户名称（必填）<input value={name} onChange={e=>setName(e.target.value)} maxLength={100}/></label>}
    {account&&<label className="field">连接<select value={connection?.id||''} onChange={e=>resume(links.find(c=>c.id===e.target.value))}><option value="">创建新连接</option>{links.filter(c=>c.account_id===account&&c.adapter_id===adapter.id).map(c=><option key={c.id} value={c.id}>{m.methods[c.method]?.label||c.method} · {c.verified?'已核对':'待核对'}</option>)}</select></label>}
    {connection?.verified&&<button className="secondary" onClick={()=>setStep(4)}>管理已有同步计划</button>}
   </>}
   {step===1&&<><p>账户：{selected?.name}</p><label className="field">同步方式（必填）<select value={method} disabled={!!connection} onChange={e=>{const id=e.target.value;setAuth('');setPassword('');setEditingAuth(false);setEditingPassword(false);setApiCredentials({});setEditingCredentials(false);setMethod(id);setScopes(defaultScopes(m.methods[id]));setConfig(defaults(m.methods[id].config));setAccepted(false);setNavigation(false);setBrowserActions(false);setSaveBrowserSession(false)}}>{selectableMethods.map(([id,v]:[string,any])=><option key={id} value={id}>{v.label}</option>)}</select></label>{connection&&selectableMethods.length>1&&<p className="help">已有连接的同步方式已固定。切换方式请返回“选择账户”，选择“创建新连接”；其他可用方式：{selectableMethods.filter(([id])=>id!==method).map(([,v]:[string,any])=>v.label).join('、')}。</p>}<p className="help">至少选择一个范围；各范围单独记录，共同核对后一起入账。</p>{selectedMethod.scopes.map((id:string)=><label key={id} className="checkbox"><input type="checkbox" checked={scopes.includes(id)} onChange={e=>setScopes(v=>e.target.checked?[...v,id]:v.filter(s=>s!==id))}/><span>{m.scopes[id].label}<small className="help"> · {m.scopes[id].description}</small></span></label>)}</>}
   {step===2&&<>{reuseNotice&&<p className="notice" role="status">{reuseNotice}</p>}
    <ApiCredentialFields fields={apiFields} definitions={m.credentials} values={apiCredentials} saved={savedApi} editing={editingCredentials} onChange={(id,value)=>setApiCredentials(v=>({...v,[id]:value}))} onEdit={()=>{setApiCredentials({});setEditingCredentials(true)}} onCancel={()=>{setApiCredentials({});setEditingCredentials(false);setError('')}} authorization={accessConsent} saveControl={<button className="secondary api-credentials-save" disabled={!accepted||credentialFields(m,method).some(id=>!apiCredentials[id])} onClick={()=>void work(()=>saveInformation(false))}>保存 API 凭证</button>}/>
    {Object.entries(selectedMethod.config).map(([id,f]:[string,any])=><label className="field" key={id}>{f.label}（{f.required?'必填':'选填'}）{f.type==='boolean'?<input type="checkbox" checked={config[id]??f.default??false} onChange={e=>setConfig(v=>({...v,[id]:e.target.checked}))}/>:f.type==='choice'?<select value={config[id]??''} onChange={e=>setConfig(v=>({...v,[id]:e.target.value}))}><option value="">请选择</option>{f.choices.map((s:string)=><option key={s}>{s}</option>)}</select>:<input type={f.type==='integer'?'number':'text'} value={config[id]??''} maxLength={f.max_length} min={f.minimum} max={f.maximum} onChange={e=>setConfig(v=>({...v,[id]:e.target.value===''?undefined:f.type==='integer'?Number(e.target.value):e.target.value}))}/>}<small>{f.description}</small></label>)}
    {selectedMethod.kind==='file'&&<FileDropZone label="完整持仓文件（必填）" accept={fileAccept(m,method)} maxBytes={12*1024*1024} file={file} disabled={busy} onChange={setFile} nextAction="保存并继续"/>}
    {selectedMethod.kind==='mail'&&<MailboxConnection config={mail?.mail_connection} api={api} onEditingChange={setMailboxEditing} onChange={()=>{setAuth('');setEditingAuth(false);void readMail()}} authentication={provider=>provider==='microsoft'?<MicrosoftConnect status={mail?.microsoft} api={api} onChange={()=>void readMail()}/>:<SecretCredentialField label="邮箱授权码" scope="共用投资邮箱；所有邮件同步连接共用，修改后需重新确认已有邮件连接。" saved={!!mail?.credentials?.mail?.auth_code} editing={editingAuth} value={auth} maxLength={300} description="请使用 IMAP 授权码或应用密码，服务商允许时也可用独立邮箱密码。点保存后加密保存，不读取邮件。" onChange={setAuth} onEdit={()=>{setAuth('');setEditingAuth(true)}} onCancel={()=>{setAuth('');setEditingAuth(false);setError('')}} onSave={()=>void work(saveMailAuth)}/>}/>}
    {hasPdfPassword&&<SecretCredentialField label="PDF 密码" scope="仅当前连接；其他账户或同步方式的 PDF 密码分别保存，互不覆盖。" saved={!!connection?.credentials?.pdf_password} editing={editingPassword} value={password} maxLength={200} description="仅加密 PDF 需要；未加密可留空继续。保存只在本机加密保存，不读取来源；继续首次核对前再确认下方访问范围。" onChange={setPassword} onEdit={()=>{setPassword('');setEditingPassword(true)}} onCancel={()=>{setPassword('');setEditingPassword(false);setError('')}} onSave={()=>void work(savePdfPassword)}/>}
    <h4>此连接的授权范围</h4><ConnectorPermissions manifest={m} method={method} scopes={scopes} config={config}/>{!editingApi&&accessConsent}
    {needsNavigation&&<label className="checkbox"><input type="checkbox" checked={navigation} onChange={e=>setNavigation(e.target.checked)}/>我另外授权在上述目标软件中切换页面、选择分组和刷新等已列出的操作。发布者声明不能保证每个控件都没有业务副作用。</label>}
    {needsBrowserActions&&<BrowserActionConsent checked={browserActions} onChange={setBrowserActions}/>}
   </>}
   {(step===1||step===3&&!preview)&&<SyncDataSummary items={syncDataScopes(m,method,scopes)}/>}
   {step===3&&!preview&&needsBaseline&&connection&&<ConnectorBaseline key={connection.id} definition={selectedMethod.baseline} connection={connection} api={api} busy={busy} onReady={setBaselineReady} onBusy={setBaselineBusy} onChange={async()=>{const links=await reload();setConnection(links.find((c:any)=>c.id===connection.id));setPreview(null)}}/>}
   {step===3&&<>{preview?<><ConnectorPreview preview={preview} manifest={m}/>{preview.browser_session_available&&<BrowserSessionOptions checked={saveBrowserSession} onChange={setSaveBrowserSession}/>}{preview.snapshots.some((s:any)=>s.summary.valuation!=='source')&&<label className="checkbox"><input type="checkbox" checked={approveQuotes} onChange={e=>setApproveQuotes(e.target.checked)}/>允许查询已核对标的的公开价格（选填，不发送数量和成本；未知映射仍不查询）</label>}</>:<><p className="notice">连接已保存。查询后先预览，确认前不会覆盖持仓。</p>{selectedMethod.kind==='desktop'&&<p className="help">请先登录目标软件，{selectedMethod.start_page?<>并切换到“{selectedMethod.start_page}”页面。</>:<>打开包说明中的起始页面。</>}查询时会显示该窗口，请保持它在前台；右下角提示读取进度，完成后返回这里核对。</p>}{selectedMethod.kind==='browser'&&<p className="help">查询时打开独立 Edge 窗口；请扫码或登录，读取期间暂勿关闭。右下角小窗会提示进度；预览就绪时登录窗口会自动关闭，再返回这里核对并保存。可在下方取消读取。</p>}</>}{selectedMethod.kind==='browser'&&connection.credentials?.browser&&<button className="secondary" disabled={busy} onClick={()=>void work(relogin)}>清除登录状态并重新登录</button>}</>}
   {step===4&&!planNeedsReload&&<>{canSchedule&&connection.pending_schedule?.mode!=='off'&&connection.pending_schedule&&<label className="checkbox"><input type="checkbox" checked={restorePlan} onChange={e=>setRestorePlan(e.target.checked)}/>恢复之前的计划：{pendingScheduleText(connection.pending_schedule)}</label>}<label className="field">同步频率（选填，默认仅手动）<select value={canSchedule?frequency:'off'} disabled={!canSchedule||restorePlan} onChange={e=>setFrequency(e.target.value)}><option value="off">仅手动</option>{['1','5','30','60','1440'].map(v=><option key={v} value={v}>每 {v} 分钟</option>)}</select></label>{!canSchedule&&<p className="help">{selectedMethod.kind==='desktop'?'桌面读取需要前台窗口，仅支持手动同步；点击查询时会显示应用。':selectedMethod.kind==='file'?'文件导入需要每次选择文件，仅支持手动。':browserNeedsSession&&connection?.identity_kind==='stable'?'尚未保存有效登录状态。请重新查询，确认持仓时勾选保存登录状态后再设置计划。':'此来源需每次手动核对账户。'}</p>}</>}
   {step===4&&!planNeedsReload&&!canSchedule&&connection.pending_schedule&&connection.pending_schedule.mode!=='off'&&<p className="help">{selectedMethod.kind==='desktop'?'之前的桌面自动计划已关闭；持仓、历史和人工设置保留，后续请手动读取。':'已保留之前的计划配置，当前仍仅手动；具备自动同步条件后可重新核对并恢复。'}</p>}
   {error&&error!==accessError&&<p ref={errorNotice} tabIndex={-1} role="alert" className="notice danger">{error}</p>}{busy&&!savingPreview&&<p role="status" className="wizard-busy"><LoaderCircle size={16} className="spin"/><span>{progress||'正在处理…'}{readingPreview&&<small className="wizard-elapsed">已用时 {Math.floor(elapsed/60)}:{String(elapsed%60).padStart(2,'0')} · 完成核对后显示预览</small>}</span></p>}
  </div></fieldset></div>
  <div className="modal-actions"><button className="secondary wizard-back" disabled={busy||baselineBusy} onClick={()=>{if(step===0)onClose();else{if(preview&&connection)void api('/connectors/connections/'+connection.id+'/cancel',{}).catch(()=>{});if(step===4)setSetupNotice(null);setStep(step===4?0:step-1);setError('');setPreview(null);setAccepted(false);setNavigation(false);setBrowserActions(false);setSaveBrowserSession(false)}}}><ArrowLeft size={15}/>{step===0?'取消':'上一步'}</button>{step===0&&connection&&<ConnectionDeleteControl target={{connection_id:connection.id}} api={api} disabled={busy} onDone={()=>{onChange();onClose()}}/>}{readingPreview&&connection&&<button className="secondary" onClick={()=>void api('/connectors/connections/'+connection.id+'/cancel',{}).catch(e=>setError(e.message))}>取消读取</button>}<button className="primary" disabled={busy||baselineBusy||!loaded||(step===2&&secretDraft)||(step===2&&selectedMethod.kind==='mail'&&mailboxEditing)||(step===0&&!account&&!name.trim())||(step===3&&!preview&&needsBaseline&&!baselineReady)} onClick={()=>void work(next)}>{nextButtonLabel()}{savingPreview?<LoaderCircle size={16} className="spin"/>:<ArrowRight size={16}/>}</button></div>
 </Modal>;
}

export function pendingScheduleText(schedule:any){
 if(!schedule||schedule.mode==='off')return '仅手动';
 return schedule.mode==='daily'?`每天 ${schedule.times.join('、')}（${schedule.timezone}）`:`每 ${schedule.minutes} 分钟（${schedule.timezone}）`;
}

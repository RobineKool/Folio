import {useEffect,useRef,useState,type ReactNode} from 'react';
import {CheckCircle2} from 'lucide-react';

type MailConfig={username?:string;host?:string;mail_provider?:string};
type MailProfile={username:string;host:string;mail_provider:string};
const profile=(value?:MailConfig):MailProfile=>({username:value?.username?.trim()||'',host:value?.host||'imap.163.com',mail_provider:value?.mail_provider||'imap'});
export function MailboxConnection({config,api,onChange,authentication,onEditingChange}:{config?:MailConfig;api:(path:string,body?:unknown)=>Promise<any>;onChange:()=>void;authentication?:(provider:string)=>ReactNode;onEditingChange?:(editing:boolean)=>void}){
 const [saved,setSaved]=useState<MailProfile|null>(()=>config?.username?.trim()?profile(config):null);
 const [draft,setDraft]=useState<MailProfile>(()=>profile(config)),[editing,setEditing]=useState(()=>!config?.username?.trim());
 const [busy,setBusy]=useState(false),[error,setError]=useState('');
 const emailInput=useRef<HTMLInputElement>(null),editButton=useRef<HTMLButtonElement>(null),focusRequested=useRef(false);
 useEffect(()=>{const value=profile(config);setSaved(value.username?value:null);setDraft(value);setEditing(!value.username);setError('')},[config?.username,config?.host,config?.mail_provider]);
 useEffect(()=>{onEditingChange?.(editing)},[editing,onEditingChange]);
 useEffect(()=>{if(focusRequested.current){(editing?emailInput.current:editButton.current)?.focus();focusRequested.current=false}},[editing]);
 function change(key:keyof MailProfile,value:string){setDraft(v=>({...v,[key]:value}));setError('')}
 function edit(){setDraft(saved!);setError('');focusRequested.current=true;setEditing(true)}
 function cancel(){setDraft(saved!);setError('');focusRequested.current=true;setEditing(false)}
 async function save(){
  if(busy||!draft.username.trim())return;
  const value=profile(draft);setBusy(true);setError('');
  try{await api('/mail/connection',value);setSaved(value);setDraft(value);focusRequested.current=true;setEditing(false);onChange()}
  catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <><section className="connection-form-section"><h3><span>1</span>邮箱地址与收件方式</h3>
  {saved&&!editing?<div className="mailbox-profile-saved">
   <CheckCircle2 size={24} aria-hidden="true"/><strong role="status">{saved.username} 已保存</strong>
   <span>{saved.mail_provider==='microsoft'?'Outlook / Microsoft · 授权登录':'IMAP · '+saved.host}</span>
   <p>继续配置时沿用此邮箱。登录授权在下方单独设置，读取结果以首次核对为准。</p>
   <button ref={editButton} className="secondary" onClick={edit}>修改已保存邮箱</button>
  </div>:<>
   {saved&&<p className="help">当前仍使用 {saved.username}。修改尚未保存；更换共用邮箱后，已有邮件连接需要重新确认。</p>}
   <fieldset className="mailbox-edit-fields" disabled={busy}>
    <label className="field">投资收件邮箱<input ref={emailInput} type="email" maxLength={180} value={draft.username} onChange={e=>change('username',e.target.value)} placeholder="填写转发后最终收件的邮箱"/></label>
    <div className="form-grid"><label>邮箱连接方式<select value={draft.mail_provider} onChange={e=>change('mail_provider',e.target.value)}><option value="imap">其他邮箱 · IMAP 授权码</option><option value="microsoft">Outlook / Microsoft · 授权登录</option></select></label>
    {draft.mail_provider==='imap'&&<label>IMAP 服务<select value={draft.host} onChange={e=>change('host',e.target.value)}><option value="imap.163.com">163 邮箱 · imap.163.com</option><option value="imap.qq.com">QQ 邮箱 · imap.qq.com</option><option value="imap.126.com">126 邮箱</option><option value="imap.gmail.com">Gmail</option></select></label>}</div>
    <div className="form-actions">{saved&&<button className="secondary" onClick={cancel}>取消修改，沿用已保存邮箱</button>}<button className="secondary" onClick={()=>void save()} disabled={!draft.username.trim()}>{busy?'保存中…':'保存共用邮箱'}</button></div>
   </fieldset>
   <p className="help">先保存邮箱地址与收件方式，再设置登录授权或继续下一步。</p>
  </>}
  {error&&<div className="notice danger" role="alert">{error}</div>}</section>{saved&&!editing&&authentication?.(saved.mail_provider)}
 </>;
}

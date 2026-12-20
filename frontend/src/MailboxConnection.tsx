import {useEffect,useRef,useState,type ReactNode} from 'react';
import {CheckCircle2} from 'lucide-react';

const hosts: Record<string,string> = {
 'imap.163.com':'163 邮箱 · imap.163.com', 'imap.qq.com':'QQ 邮箱 · imap.qq.com',
 'imap.126.com':'126 邮箱', 'imap.gmail.com':'Gmail', 'imap.mailbox.org':'mailbox.org',
 'disroot.org':'Disroot', 'imap.purelymail.com':'Purelymail',
};
type MailProfile={username:string;host:string;mail_provider:string;port:number;security:string;login:string;route:string;proxy_url:string};
type MailConfig=Partial<MailProfile>;
const profile=(value?:MailConfig):MailProfile=>({
 username:value?.username?.trim()||'',host:value?.host?.trim()||'imap.163.com',mail_provider:value?.mail_provider||'imap',
 port:value?.port??993,security:value?.security||'tls',login:value?.login?.trim()||'',route:value?.route||'direct',proxy_url:value?.proxy_url||'',
});
const custom=(value:MailProfile)=>!Object.hasOwn(hosts,value.host)||value.port!==993||value.security!=='tls'||!!value.login;
export function MailboxConnection({config,api,onChange,authentication,onEditingChange}:{config?:MailConfig;api:(path:string,body?:unknown)=>Promise<any>;onChange:()=>void;authentication?:(provider:string)=>ReactNode;onEditingChange?:(editing:boolean)=>void}){
 const [saved,setSaved]=useState<MailProfile|null>(()=>config?.username?.trim()?profile(config):null);
 const [draft,setDraft]=useState<MailProfile>(()=>profile(config)),[editing,setEditing]=useState(()=>!config?.username?.trim());
 const [busy,setBusy]=useState(false),[error,setError]=useState('');
 const [manual,setManual]=useState(()=>custom(draft)),[tested,setTested]=useState(false);
 const emailInput=useRef<HTMLInputElement>(null),editButton=useRef<HTMLButtonElement>(null),focusRequested=useRef(false);
 useEffect(()=>{const value=profile(config);setSaved(value.username?value:null);setDraft(value);setManual(custom(value));setTested(false);setEditing(!value.username);setError('')},[config?.username,config?.host,config?.mail_provider,config?.login,config?.port,config?.security,config?.route,config?.proxy_url]);
 useEffect(()=>{onEditingChange?.(editing)},[editing,onEditingChange]);
 useEffect(()=>{if(focusRequested.current){(editing?emailInput.current:editButton.current)?.focus();focusRequested.current=false}},[editing]);
 function change(key:keyof MailProfile,value:string){setDraft(v=>({...v,[key]:value}));setError('')}
 function edit(){setDraft(saved!);setManual(custom(saved!));setTested(false);setError('');focusRequested.current=true;setEditing(true)}
 function cancel(){setDraft(saved!);setManual(custom(saved!));setTested(false);setError('');focusRequested.current=true;setEditing(false)}
 async function probe(){
  if(!saved||busy)return;
  setBusy(true);setTested(false);setError('');
  try{await api('/mail/test',saved);setTested(true)}
  catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 const invalid=draft.mail_provider==='imap'&&(!draft.host.trim()||!Number.isInteger(draft.port)||draft.port<1||draft.port>65535||(draft.route==='manual'&&!draft.proxy_url.trim()));
 async function save(){
  if(busy||invalid||!draft.username.trim())return;
  const value=profile(draft);setBusy(true);setError('');
  try{const result=await api('/mail/connection',value);const stored=profile(result?.profile||value);setSaved(stored);setDraft(stored);focusRequested.current=true;setEditing(false);onChange()}
  catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <><section className="connection-form-section"><h3><span>1</span>邮箱地址与收件方式</h3>
  {saved&&!editing?<div className="mailbox-profile-saved">
   <CheckCircle2 size={24} aria-hidden="true"/><strong role="status">{saved.username} 已保存</strong>
   <span>{saved.mail_provider==='microsoft'?'Outlook / Microsoft · 授权登录':'IMAP · '+saved.host+' · '+saved.port+' · '+saved.security.toUpperCase()+' · '+(saved.route==='manual'?saved.proxy_url:saved.route==='system'?'系统代理':'直连')}</span>
   <p>继续配置时沿用此邮箱。登录授权在下方单独设置，读取结果以首次核对为准。</p>
   {saved.mail_provider==='imap'&&<>
    {saved.login&&<span>登录名 · {saved.login}</span>}
    <button className="secondary" onClick={()=>void probe()} disabled={busy}>{busy?'正在测试…':'测试已保存的连接'}</button>
    {tested&&<p role="status">登录成功，已只读打开收件箱。未读取邮件。</p>}
   </>}
   <button disabled={busy} ref={editButton} className="secondary" onClick={edit}>修改已保存邮箱</button>
  </div>:<>
   {saved&&<p className="help">当前仍使用 {saved.username}。修改尚未保存；更换地址、登录名、服务器或加密方式后需重新授权并确认已有连接。</p>}
   <fieldset className="mailbox-edit-fields" disabled={busy}>
    <label className="field">投资收件邮箱<input ref={emailInput} type="email" maxLength={180} value={draft.username} onChange={e=>change('username',e.target.value)} placeholder="填写转发后最终收件的邮箱"/></label>
    <div className="form-grid"><label>邮箱连接方式<select value={draft.mail_provider} onChange={e=>change('mail_provider',e.target.value)}><option value="imap">IMAP · 授权码或应用密码</option><option value="microsoft">Outlook / Microsoft · 授权登录</option></select></label>
    {draft.mail_provider==='imap'&&<label>IMAP 服务<select value={manual?'custom':draft.host} onChange={e=>{
      const host=e.target.value;setManual(host==='custom');setError('');
      setDraft(v=>({...v,host:host==='custom'?'':host,port:993,security:'tls',login:''}));
    }}>{Object.entries(hosts).map(([id,name])=><option key={id} value={id}>{name}</option>)}<option value="custom">自定义 IMAP 服务器</option></select></label>}</div>
    {draft.mail_provider==='imap'&&<>
     {manual&&<>
      <div className="form-grid">
       <label>IMAP 服务器<input value={draft.host} maxLength={253} placeholder="imap.example.com" onChange={e=>change('host',e.target.value)}/></label>
       <label>登录名（默认使用邮箱地址）<input value={draft.login} maxLength={180} placeholder={draft.username||'可选'} onChange={e=>change('login',e.target.value)}/></label>
       <label>加密方式<select value={draft.security} onChange={e=>{const security=e.target.value;setDraft(v=>({...v,security,port:security==='tls'?993:143}))}}><option value="tls">SSL / TLS</option><option value="starttls">STARTTLS</option></select></label>
       <label>端口<input type="number" min={1} max={65535} value={draft.port||''} onChange={e=>setDraft({...draft,port:Number(e.target.value)})}/></label>
      </div>
      <p className="help">请核对服务商提供的域名。仅在证书验证通过后登录，不支持明文连接或仅限 OAuth 的通用登录。</p>
     </>}
     <div className="form-grid"><label>邮箱网络<select value={draft.route} onChange={e=>change('route',e.target.value)}>
      <option value="direct">直接连接（含 TUN）</option><option value="system">Windows 系统代理</option><option value="manual">本机 HTTP / 混合代理</option>
     </select></label>
     {draft.route==='manual'&&<label>本机代理地址<input value={draft.proxy_url} maxLength={200} placeholder="http://127.0.0.1:7890" onChange={e=>change('proxy_url',e.target.value)}/></label>}</div>
    </>}
    <div className="form-actions">{saved&&<button className="secondary" onClick={cancel}>取消修改，沿用已保存邮箱</button>}<button className="secondary" onClick={()=>void save()} disabled={invalid||!draft.username.trim()}>{busy?'保存中…':'保存共用邮箱'}</button></div>
   </fieldset>
   <p className="help">先保存邮箱地址与收件方式，再设置登录授权或继续下一步。</p>
  </>}
  {error&&<div className="notice danger" role="alert">{error}</div>}</section>{saved&&!editing&&authentication?.(saved.mail_provider)}
 </>;
}

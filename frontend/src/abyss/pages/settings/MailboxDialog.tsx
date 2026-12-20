// Reuse the established mailbox credential workflow inside the A dialog skin.
import {useEffect, useState} from 'react';
import {Modal} from '../../../Modal';
import {MailboxConnection} from '../../../MailboxConnection';
import {SecretCredentialField} from '../../../SecretCredentialField';
import {MicrosoftConnect} from '../../../MicrosoftConnect';
type Api = (path: string, body?: unknown, method?: string) => Promise<any>;
export function MailboxDialog({data,api,onChange,notify,onClose}:{data:any;api:Api;onChange:()=>void;notify:(message:string)=>void;onClose:()=>void}) {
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

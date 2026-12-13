import React, {useEffect, useRef, useState} from 'react';
import {ExternalLink, LoaderCircle, ShieldCheck} from 'lucide-react';

type Status = {connected:boolean;needs_auth:boolean;username:string;client_id:string};
type Flow = {flow_id:string;user_code:string;verification_uri:string;expires_at:number;interval:number};
type Props = {
 status?:Status;
 api:(path:string,body?:unknown,method?:string)=>Promise<any>;
 onChange:()=>void;
};

export function MicrosoftConnect({status,api,onChange}:Props){
 const [clientId,setClientId]=useState(''),[username,setUsername]=useState('');
 const [flow,setFlow]=useState<Flow|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 const changed=useRef(onChange);changed.current=onChange;
 useEffect(()=>{if(status){setClientId(status.client_id);setUsername(status.username)}},[status?.client_id,status?.username]);
 useEffect(()=>{
  if(!flow)return;
  let alive=true,timer:ReturnType<typeof setTimeout>;
  async function poll(){
   if(!alive)return;
   if(Date.now()/1000>=flow!.expires_at){setFlow(null);setError('登录码已过期，请重新开始授权。');return}
   try{
    const r=await api('/microsoft/poll',{flow_id:flow!.flow_id});
    if(!alive)return;
    if(r.status==='connected'){setFlow(null);setMessage('已连接 '+r.username+'。请保存 PDF 密码，再到“同步任务 → 邮件规则与计划”设置筛选与对应账户。');changed.current();return}
    timer=setTimeout(poll,Math.max(r.interval||5,5)*1000);
   }catch(e){if(alive){setFlow(null);setError((e as Error).message);changed.current()}}
  }
  timer=setTimeout(poll,flow.interval*1000);
  return()=>{alive=false;clearTimeout(timer);void api('/microsoft/cancel',{flow_id:flow.flow_id}).catch(()=>{})};
 },[flow]);
 async function start(){setBusy(true);setError('');setMessage('');try{setFlow(await api('/microsoft/start',{client_id:clientId.trim(),username:username.trim()}))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function disconnect(){
  if(!confirm('断开本机的微软邮箱授权？已有持仓和邮件仍保留。'))return;
  setBusy(true);setError('');
  try{await api('/microsoft/connection',undefined,'DELETE');setFlow(null);setMessage('本机授权已清除。如需在微软端撤销同意，请进入 Microsoft 账户的应用权限管理。');changed.current()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <div className="microsoft-connect">
  <div className="oauth-title"><ShieldCheck size={18}/><strong>Outlook / Microsoft 授权登录</strong><span className={'status '+(status?.connected?'success':'')}>{status?.connected?'已授权':status?.needs_auth?'需重新授权':'未连接'}</span></div>
  <p className="help">使用投资专用 Outlook 邮箱。微软授权允许读取该邮箱邮件；程序只检查收件箱并提取匹配的结单，不申请发信或修改邮件权限。</p>
  <details className="oauth-guide"><summary>首次连接：如何获取应用 ID？</summary>
   <ol><li>在 <a href="https://entra.microsoft.com/" target="_blank" rel="noopener noreferrer">Microsoft Entra 管理中心</a>打开“应用注册 → 新注册”，名称可填“持仓簿个人版”。</li>
    <li>支持的账户类型选择“仅个人 Microsoft 账户”，或同时支持个人账户的选项。</li>
    <li>在“身份验证 → 高级设置”中启用“允许公共客户端流”。本方式不需要回调地址或客户端密码。</li>
    <li>在“API 权限”中添加 Microsoft Graph 的<strong>委托权限</strong> Mail.Read 和 User.Read，复制概述页的“应用程序（客户端）ID”。</li></ol>
   <p className="help">注册需要可用的 Entra 租户及应用注册权限；只有新建 Outlook 邮箱不一定具备这些条件。遇到租户或订阅提示时先查看指南，无需购买 Microsoft 365 来尝试解决。</p>
   <a href="/api/microsoft/guide" target="_blank" rel="noopener noreferrer">打开完整设置与测试指南 <ExternalLink size={13}/></a>
  </details>
  <label className="field">Application (client) ID<input value={clientId} onChange={e=>setClientId(e.target.value)} disabled={!!flow||busy} placeholder="你自己注册的应用 ID（不是密码）" autoComplete="off"/></label>
  <label className="field">投资专用 Outlook 主邮箱<input type="email" value={username} onChange={e=>setUsername(e.target.value)} disabled={!!flow||busy} placeholder="从 Outlook 账户信息复制完整地址" autoComplete="off"/></label>
  {flow?<div className="oauth-code"><p>在微软页面输入此登录码，并登录上面填写的投资邮箱：</p><strong aria-label="微软登录码">{flow.user_code}</strong><a className="secondary" href={flow.verification_uri} target="_blank" rel="noopener noreferrer">打开微软授权页面 <ExternalLink size={15}/></a><p className="help"><LoaderCircle size={14} className="spin"/> 等待授权，将自动检查结果。请勿分享登录码。</p><button className="text-button" onClick={()=>setFlow(null)}>取消本次登录</button></div>:<div className="form-actions"><button className="secondary" disabled={busy||!clientId.trim()||!username.trim()} onClick={start}>{busy?<LoaderCircle className="spin" size={15}/>:<ShieldCheck size={15}/>} {status?.connected?'重新授权':'开始微软授权'}</button>{(status?.connected||status?.needs_auth)&&<button className="text-button" disabled={busy} onClick={disconnect}>断开微软授权</button>}</div>}
  {error&&<div className="notice danger">{error}</div>}{message&&<div className="notice">{message}</div>}
 </div>;
}

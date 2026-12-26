import React, {useEffect, useState} from 'react';
import {LoaderCircle} from 'lucide-react';

type Config = {mode:'system'|'direct'|'manual'|'tun';proxy_url:string;route:string;error:string};
type Props = {status?:Config;api:(path:string,body?:unknown,method?:string)=>Promise<any>;onChange:()=>void};

export function ApiNetwork({status,api,onChange}:Props){
 const [mode,setMode]=useState<Config['mode']>('system'),[url,setUrl]=useState('');
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 useEffect(()=>{if(status){setMode(status.mode);setUrl(status.proxy_url)}},[status?.mode,status?.proxy_url]);
 async function save(){
  setBusy(true);setError('');setMessage('');
  try{const result=await api('/settings/api-network',{mode,proxy_url:mode==='manual'?url:''});setMessage(result.error||'已保存，下次同步使用：'+result.route);onChange()}
  catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <div className="api-network"><h2>API 与行情网络连接</h2>
  <label className="field">连接方式<select value={mode} onChange={e=>{setMode(e.target.value as Config['mode']);setMessage('');setError('')}} disabled={busy}>
   <option value="system">跟随 Windows 本地代理（推荐）</option><option value="manual">手动填写本地代理</option><option value="tun">TUN 兼容（HTTPS DNS）</option><option value="direct">直接连接</option>
  </select></label>
  {mode==='manual'&&<label className="field">HTTP／混合代理地址<input value={url} onChange={e=>{setUrl(e.target.value);setMessage('')}} placeholder="http://127.0.0.1:10808" disabled={busy}/></label>}
  <p className="help">V2RayN 常用 10808，Clash Verge 常用 7897，以软件实际端口为准。跟随模式会在每次同步时读取 Windows 已启用的本地代理；手动模式使用填写的地址。</p>
  <p className="help">当前保存设置的路径：{status?.error||status?.route||'读取中…'}。API 适配包和公开行情共用此设置，邮箱连接不受影响。代理使用 HTTP 隧道，连接仍校验证书并使用 HTTPS。</p>
  <p className="help">使用本地代理或 TUN 兼容模式时，适配包通过 Cloudflare（cloudflare-dns.com）的 HTTPS DNS 服务解析域名。仅发送域名和记录类型，不发送密钥、请求路径或持仓。解析后仍校验公网 IP 和服务证书。直接连接使用本机 DNS。</p>
  {mode==='tun'&&<p className="help">请先在代理软件中开启 TUN。此模式跳过 Windows HTTP 代理，使用系统路由，可避开本机 DNS 返回的虚拟地址。关闭 TUN 后仍使用系统当前路由。如果 HTTPS DNS 超时，可改选“手动填写本地代理”，填入代理软件显示的 HTTP／混合端口。</p>}
  <button className="secondary" disabled={busy||(mode==='manual'&&!url.trim())} onClick={save}>{busy&&<LoaderCircle size={15} className="spin"/>}保存网络设置</button>
  {error&&<div className="notice danger">{error}</div>}{message&&<p className="help" role="status">{message}</p>}
 </div>;
}

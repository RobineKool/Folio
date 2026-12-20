import {useEffect, useRef, useState} from 'react';
import {RefreshCw} from 'lucide-react';

type Status = {
  current:string; latest:string; checked:string; error:string; releases:string;
  installed:boolean; enabled:boolean; busy:boolean; ready:boolean; available:boolean;
};
type Props = {api:(path:string,body?:unknown)=>Promise<Status>; classic?:boolean};

export function SoftwareUpdate({api,classic=false}:Props) {
  const [info,setInfo]=useState<Status>();
  const [error,setError]=useState('');
  const [saving,setSaving]=useState(false);
  const sequence=useRef(0);
  async function request(action='',body?:unknown) {
    const id=++sequence.current;
    if(action)setSaving(true);
    try {
      const result=await api('/updates'+action,body);
      if(sequence.current===id){setInfo(result);setError('')}
    } catch(e) { if(sequence.current===id)setError((e as Error).message) }
    finally { if(sequence.current===id)setSaving(false) }
  }
  useEffect(()=>{
    if(saving)return;
    const timer=window.setTimeout(()=>void request(),!info&&!error?0:info?.busy?1000:30000);
    return ()=>window.clearTimeout(timer);
  },[info,error,saving]);
  const status=error||info?.error||(info?.busy?'正在检查版本与更新文件…':
    info?.ready?'已验签。请从系统托盘退出持仓簿，安装将在退出后自动完成。':
    info?.available?'有新版本 v'+info.latest:info?.checked?'当前已是最新正式版':info?'尚未检查':'正在读取…');
  const button=classic?'secondary':'btn btn-ghost btn-sm';
  return <section className={classic?'connection-runtime update-classic':'pnl set-pnl'}>
    <div className={classic?'connection-runtime':'set-row'}>
      <span className="set-label"><b>{info?.installed?'自动更新':'自动检查更新'}{info?' · v'+info.current:''}</b>
        <small>{info?.installed?'启动后及每 6 小时检查 GitHub 正式版。后台下载，正常退出后安装，关闭开关会取消待安装任务。':'源码版仅检查 GitHub 正式版，保留本地代码。'}</small>
      </span>
      <button type="button" className={classic?'secondary':'tgl'} role="switch" aria-checked={!!info?.enabled} aria-label="自动检查软件更新"
        disabled={saving||!info} onClick={()=>void request('/settings',{enabled:!info?.enabled})}>
        {!classic&&<i/>}{info?.enabled?'已开启':'已关闭'}
      </button>
    </div>
    <div className={classic?'connection-runtime':'set-row'}>
      <span className="set-label" role="status"><b>{status}</b>
        {info?.checked&&<small>上次检查 · {new Date(info.checked).toLocaleString('zh-CN')}</small>}
      </span>
      <div className="software-actions">
        {info?.available&&<a className={button} href={info.releases} target="_blank" rel="noreferrer">发行说明</a>}
        {info?.installed&&info.available&&!info.ready&&!info.enabled&&<button className={button} disabled={saving||info.busy}
          onClick={()=>void request('/download',{})}>下载并在退出后安装</button>}
        <button type="button" className={button} disabled={saving||info?.busy} onClick={()=>void request('/check',{})}>
          <RefreshCw size={15} className={info?.busy?'spin':''}/>检查更新
        </button>
      </div>
    </div>
  </section>;
}

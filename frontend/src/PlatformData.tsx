import {useEffect,useState} from 'react';
import {Database,LoaderCircle,Trash2} from 'lucide-react';

type Api=(path:string,body?:unknown)=>Promise<any>;
type DataStatus={has_data:boolean;accounts:number;connections:number;credentials:number;imports:number;holdings:number;history:number};
export function localDataText(data?:DataStatus){
 if(!data)return '正在核对本地数据';
 if(!data.has_data)return '本地无数据';
 const counts:[number,string][]=[[data.accounts,'个账户'],[data.connections,'个连接'],[data.credentials,'组专用凭证'],[data.imports,'条导入记录'],[data.history,'条相关记录']];
 return '本地存在 '+counts.filter(([count])=>count>0).map(([count,label])=>count+' '+label).join('、')+' 数据';
}

export function usePlatformData(item:any,api:Api,active=true){
 const [data,setData]=useState<DataStatus|null>(null),[loadError,setLoadError]=useState(''),[attempt,setAttempt]=useState(0);
 const status=JSON.stringify(item.local_data);
 useEffect(()=>{
  if(!active)return;
  let alive=true;setData(null);setLoadError('');
  void api('/imports/removal-preview',{adapter_id:item.id}).then(value=>{
   if(typeof value.local_data?.has_data!=='boolean')throw Error('后台尚未提供本地数据状态，请重启持仓簿后重试。');
   if(alive)setData(value.local_data);
  }).catch(e=>{if(alive)setLoadError(e.message)});
  return()=>{alive=false};
 },[api,item.id,status,active,attempt]);
 return {data,loadError,retry:()=>setAttempt(value=>value+1)};
}

export function PlatformDataPane({item,api,active,busy,onClear}:{item:any;api:Api;active:boolean;busy:boolean;onClear:(trigger:HTMLElement)=>void}){
 const {data,loadError,retry}=usePlatformData(item,api,active);
 return <div className="platform-data-pane">
  <div className="platform-data-content">
   {data?<><div className={'platform-data-overview '+(data.has_data?'has-data':'is-empty')} role="status"><Database size={20}/><div><strong>{localDataText(data)}</strong>{data.imports>0&&<p>共 {data.holdings} 条持仓明细（含历史版本）。</p>}</div></div>
    {!data.has_data&&<p className="platform-data-help">此平台当前没有账户、凭证或导入记录。</p>}</>:!loadError&&<p className="platform-data-loading" role="status"><LoaderCircle className="spin" size={16}/>正在核对本地数据…</p>}
   {loadError&&<div className="platform-data-error"><p role="alert">{loadError}</p><button className="secondary" disabled={busy} onClick={retry}>重新核对</button></div>}
  </div>
  {data?.has_data&&<div className="platform-data-actions"><small>{item.installed?'清除后保留适配包及启用状态。':'将移除此平台保留的本地数据。'}下一步核对删除范围。</small><button className="secondary adapter-cleanup-button" disabled={busy} aria-haspopup="dialog" onClick={event=>onClear(event.currentTarget)}><Trash2 size={15}/>清除本地数据…</button></div>}
 </div>
}

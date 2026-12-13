import {useEffect,useMemo,useRef,useState} from 'react';
import type {ReactNode} from 'react';
import {Check,Database,LoaderCircle,Trash2} from 'lucide-react';
import {Modal} from './Modal';
import {RemoveImportModal} from './ImportHistory';
import {AdapterPresence} from './AdapterPresence';
import {PlatformCard} from './PlatformCard';
import {localDataText,usePlatformData} from './PlatformData';
export {localDataText} from './PlatformData';

type Api=(path:string,body?:unknown)=>Promise<any>;
type Focus={id:string;stamp:number}|null;
export function platformItems(catalog:any){
 const items=new Map<string,any>();
 for(const item of catalog.bundled||[])items.set(item.id,{...item,official:true,bundled:true,installed:false});
 for(const item of catalog.retained||[])if(items.has(item.id)||item.local_data?.has_data||!item.local_data)items.set(item.id,{...items.get(item.id),...item,installed:false});
 for(const item of catalog.installed||[])items.set(item.id,{...items.get(item.id),...item,installed:true});
 return [...items.values()];
}

export function PlatformManager({catalog,api,busy,error,work,onConfigure,onPreview,onCleared,focus,onFocused,message,permissions,updateControl,importControl,children}:{catalog:any;api:Api;busy:boolean;error:string;work:(action:()=>Promise<void>)=>Promise<void>;onConfigure:(id:string)=>void;onPreview:(value:any)=>void;onCleared:()=>Promise<void>;focus:Focus;onFocused:()=>void;message:string;permissions:(value:any[])=>ReactNode;updateControl:(item:any)=>ReactNode;importControl:ReactNode;children?:ReactNode}){
 const [dialog,setDialog]=useState<{id:string;mode:'data'|'uninstall'}|null>(null),[cleanup,setCleanup]=useState(false),[highlight,setHighlight]=useState(''),[clearedFocus,setClearedFocus]=useState<string|null>(null);
 const heading=useRef<HTMLHeadingElement>(null),section=useRef<HTMLElement>(null),cleanupTrigger=useRef<HTMLElement|null>(null);
 const items=useMemo(()=>platformItems(catalog),[catalog]);
 const current=dialog&&[...(catalog.installed||[]),...(catalog.retained||[]),...(catalog.bundled||[])].find(p=>p.id===dialog.id);
 useEffect(()=>{
  if(busy||!focus||!items.some(item=>item.id===focus.id&&item.installed))return;
  let frame=0;
  function reveal(){
   const card=Array.from(section.current?.querySelectorAll<HTMLElement>('[data-adapter-id]')||[]).find(node=>node.dataset.adapterId===focus!.id);
   // Presence renders a new card after its effect commits. Keep the request
   // pending until that actual node exists instead of consuming it too early.
   if(!card){frame=requestAnimationFrame(reveal);return}
   card.focus({preventScroll:true});card.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches||card.closest('.motion-paused')?'auto':'smooth',block:'center'});setHighlight(focus!.id);onFocused();
  }
  frame=requestAnimationFrame(reveal);
  return()=>cancelAnimationFrame(frame);
 },[busy,focus,items]);
 useEffect(()=>{if(!highlight)return;const timer=window.setTimeout(()=>setHighlight(''),2400);return()=>clearTimeout(timer)},[highlight]);
 useEffect(()=>{
  if(!clearedFocus||cleanup)return;
  const frame=requestAnimationFrame(()=>{
   const card=items.some(item=>item.id===clearedFocus)?Array.from(section.current?.querySelectorAll<HTMLElement>('[data-view="data"]')||[]).find(node=>node.dataset.adapterId===clearedFocus):null;
   (card?.querySelector<HTMLElement>('.platform-management h3')||heading.current)?.focus({preventScroll:true});setClearedFocus(null);
  });
  return()=>cancelAnimationFrame(frame);
 },[clearedFocus,cleanup,items]);
 function closeCleanup(){setCleanup(false);if(dialog?.mode==='data')setDialog(null)}
 async function completeCleanup(){
  await onCleared();closeCleanup();
  if(dialog?.mode==='data')setClearedFocus(dialog.id);
 }
 return <>
  <section className="panel platform-manager-panel" ref={section} aria-labelledby="platform-manager-title"><div className="section-head"><div><h2 id="platform-manager-title" ref={heading} tabIndex={-1}>平台管理</h2><p>按平台安装适配包、配置账户和管理本地数据。官方或第三方来源会在卡片上标明。</p></div><span className="adapter-count">{(catalog.installed||[]).length} 个已安装</span></div><div className="connection-body">
   {message&&<p role="status" className="notice adapter-install-status"><Check size={18}/>{message}</p>}
   {!(catalog.installed||[]).length&&<p className="help">尚未安装券商平台。手动录入与场外现金仍可使用。</p>}
   <AdapterPresence items={items} trailing={importControl}>{p=><PlatformCard item={p} highlight={highlight===p.id} busy={busy} api={api} dataText={p.local_data_error||localDataText(p.local_data)} onConfigure={()=>onConfigure(p.id)} onInstall={()=>void work(async()=>onPreview(await api('/adapters/official/'+p.id,{})))} onClear={trigger=>{cleanupTrigger.current=trigger;setDialog({id:p.id,mode:'data'});setCleanup(true)}} onUninstall={()=>setDialog({id:p.id,mode:'uninstall'})} onAction={(action,digest)=>void work(async()=>{const result=await api('/adapters/'+p.id+'/action',{action,revision:p.revision,...(digest?{digest}:{})});if(action!=='disable')onPreview(result)})} permissions={permissions} updateControl={updateControl(p)}/>}</AdapterPresence>
   {children}
  </div></section>
  {dialog?.mode==='uninstall'&&current&&!cleanup&&<PlatformUninstallDialog item={current} api={api} busy={busy} error={error} returnFocus={heading.current} onClose={()=>setDialog(null)} onClear={()=>{cleanupTrigger.current=heading.current;setCleanup(true)}} onUninstall={()=>work(async()=>{await api('/adapters/'+current.id+'/action',{action:'uninstall',revision:current.revision});setDialog(null)})}/>}
  {dialog&&cleanup&&<RemoveImportModal returnFocus={cleanupTrigger.current} target={{adapter_id:dialog.id}} api={api} onClose={closeCleanup} onDone={completeCleanup}/>}
 </>
}

function PlatformUninstallDialog({item,api,busy,error,returnFocus,onClose,onClear,onUninstall}:{item:any;api:Api;busy:boolean;error:string;returnFocus:HTMLElement|null;onClose:()=>void;onClear:()=>void;onUninstall:()=>Promise<void>}){
 const {data,loadError,retry}=usePlatformData(item,api);
 return <Modal title={'卸载 '+item.manifest.name} className="platform-data-dialog" returnFocus={returnFocus} busy={busy} onClose={onClose}>
  <div className="modal-body"><p>卸载将移除适配包文件，停止相关同步，并清除专用凭证。账户、持仓和历史会保留，可在平台卡片中继续管理。</p>
   {data?<div className={'platform-data-overview '+(data.has_data?'has-data':'is-empty')} role="status"><Database size={22}/><div><strong>{localDataText(data)}</strong>{data.imports>0&&<p>导入记录中共 {data.holdings} 条持仓明细（含历史版本）。</p>}</div></div>:!loadError&&<p role="status"><LoaderCircle className="spin" size={16}/> 正在核对本地数据…</p>}
   {(loadError||error)&&<p role="alert" className="notice danger">{loadError||error}</p>}
   {loadError&&<button className="secondary" disabled={busy} onClick={retry}>重新核对</button>}
   {data?.has_data&&<div className="platform-data-clear"><p>清除账户、连接、专用凭证及导入历史。下一步会列出删除范围，请再次确认。</p><button className="secondary adapter-cleanup-button" disabled={busy} onClick={onClear}><Trash2 size={16}/>清除本地数据…</button></div>}
   {data&&!data.has_data&&<p>本地已无平台数据，可以直接卸载适配包。</p>}
  </div>
  <div className="modal-actions"><button className="secondary" disabled={busy} onClick={onClose}>取消</button><button className="primary" disabled={busy||!data} onClick={()=>void onUninstall()}>{busy?'正在卸载…':data?.has_data?'保留数据并卸载':'确认卸载'}</button></div>
 </Modal>
}

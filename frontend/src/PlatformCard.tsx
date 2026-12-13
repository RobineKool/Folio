import {useEffect,useId,useRef,useState} from 'react';
import type {ReactNode} from 'react';
import {ArrowDownToLine,ArrowLeft,ArrowRight,Database,Monitor,Package,ShieldCheck} from 'lucide-react';
import {Modal} from './Modal';
import {PlatformDataPane} from './PlatformData';
import {SoftwareCompatibility} from './SoftwareCompatibility';
import {ConnectorPermissions} from './ConnectorPermissions';

type Props={item:any;highlight:boolean;busy:boolean;dataText:string;api:(path:string,body?:unknown)=>Promise<any>;onConfigure:()=>void;onInstall:()=>void;onClear:(trigger:HTMLElement)=>void;onUninstall:()=>void;onAction:(action:string,digest?:string)=>void;permissions:(value:any[])=>ReactNode;updateControl:ReactNode};
type Detail='manage'|'data';
type View='overview'|Detail;

export function PlatformCard({item:p,highlight,busy,dataText,api,onConfigure,onInstall,onClear,onUninstall,onAction,permissions,updateControl}:Props){
 const [view,setView]=useState<View>('overview'),[detail,setDetail]=useState<Detail>('manage'),[showInfo,setShowInfo]=useState(false);
 const heading=useRef<HTMLHeadingElement>(null),manageButton=useRef<HTMLButtonElement>(null),dataButton=useRef<HTMLButtonElement>(null),infoButton=useRef<HTMLButtonElement>(null),previous=useRef<View>('overview');
 const paneId=useId(),retired=!!p.execution_retired;
 const infoTrigger=useRef<HTMLElement|null>(null);
 function showDetails(trigger:HTMLElement){infoTrigger.current=trigger;setShowInfo(true)}
 // Keep the outgoing detail face mounted while it slides back out of view.
 function open(next:Detail){setDetail(next);setView(next)}
 useEffect(()=>{
  if(previous.current===view)return;
  const from=previous.current;previous.current=view;
  const frame=requestAnimationFrame(()=>{(view!=='overview'?heading.current:from==='data'?dataButton.current:manageButton.current)?.focus({preventScroll:true})});
  return()=>cancelAnimationFrame(frame);
 },[view]);
 useEffect(()=>{if(!p.installed){setView(current=>current==='manage'?'overview':current);setShowInfo(false)}},[p.installed]);
 return <>
  <article className={'platform-card'+(highlight?' adapter-highlight':'')} tabIndex={-1} data-adapter-id={p.id} data-view={view}>
   <div className="platform-card-track">
    <div className="platform-card-pane platform-overview" inert={view!=='overview'||undefined} aria-hidden={view!=='overview'||undefined}>
     <div className="platform-card-heading"><span className={'platform-origin '+(p.official?'official':'third-party')}>{p.official?<ShieldCheck size={14}/>:<Package size={14}/ >}{p.official?'官方适配包':'第三方适配包'}</span><span className="platform-install-state">{retired?'需要升级':!p.installed?'未安装':p.policy_error?'缺少可用策略':p.missing?'缺少包文件':p.enabled?'已启用':'已停用'}</span></div>
     <div className="platform-overview-content"><h3 title={p.manifest.name}>{p.manifest.name}</h3><p className="platform-version" title={p.manifest.version+' · '+p.manifest.author}>{p.manifest.version} · {p.manifest.author||'Folio Contributors'}</p>
      {p.software_compatibility&&<button className="platform-compatibility-entry" aria-label={p.manifest.name+'：查看软件依赖与兼容版本'} aria-haspopup="dialog" onClick={e=>showDetails(e.currentTarget)}><Monitor size={16}/><span><strong>{p.software_compatibility.software}</strong><small>{p.software_compatibility.summary}</small></span><ArrowRight size={14}/></button>}
      <div className="platform-data-status"><Database size={16}/><span>{dataText}</span></div>
     </div>
     <div className="platform-main-actions">{retired?<div><p className="help">旧版连接已停用，需升级后重新授权并核对。持仓和历史可继续查看。</p>{p.bundled_upgrade?<button className="secondary" disabled={busy} onClick={onInstall}>检查随附新版</button>:<p className="help">请通过“导入适配包”安装新版。</p>}</div>:p.installed?<button className="secondary" disabled={busy||!p.enabled||p.missing||!!p.policy_error} onClick={onConfigure}>配置账户</button>:p.bundled?<button className="secondary" disabled={busy} onClick={onInstall}>查看并安装</button>:<span className="help">可通过下方“导入适配包”重新安装</span>}
      <button ref={dataButton} className="text-button" disabled={busy} aria-controls={paneId} onClick={()=>open('data')}>管理数据</button>
     </div>
     <div className="platform-card-footer">{p.installed?<button ref={manageButton} className="text-button platform-manage-entry" disabled={busy} aria-controls={paneId} onClick={()=>open('manage')}>管理适配包<ArrowRight size={16}/></button>:<span>安装后可管理版本与权限</span>}</div>
    </div>
    <div id={paneId} className="platform-card-pane platform-management" inert={view==='overview'||undefined} aria-hidden={view==='overview'||undefined}>
     <div className="platform-management-nav"><button className="text-button" onClick={()=>setView('overview')}><ArrowLeft size={16}/>返回</button><span>{detail==='data'?'数据管理':'适配包管理'}</span></div>
     <h3 ref={heading} tabIndex={-1} title={p.manifest.name}>{p.manifest.name}</h3><p className="platform-version">{p.manifest.version} · {retired?'需要升级':!p.installed?'未安装':p.enabled?'已启用':'已停用'}</p>
     {detail==='data'?<PlatformDataPane item={p} api={api} active={view==='data'} busy={busy} onClear={onClear}/>:p.installed&&<div className="platform-management-content">
      <button ref={infoButton} className="secondary platform-info-button" disabled={busy} aria-haspopup="dialog" onClick={e=>showDetails(e.currentTarget)}><ShieldCheck size={16}/>查看权限与发布信息<ArrowRight size={15}/></button>
      {updateControl}
      <div className="platform-package-actions">{!p.missing&&<a className="secondary" href={'/api/adapters/'+p.id+'/export'} download><ArrowDownToLine size={14}/>导出包</a>}
       {!retired&&!p.enabled&&!p.missing&&<button className="secondary" disabled={busy} onClick={()=>onAction('enable')}>重新启用</button>}
       {p.enabled&&<button className="text-button" disabled={busy} onClick={()=>onAction('disable')}>停用</button>}
       <button className="text-button" disabled={busy} onClick={onUninstall}>卸载</button>
      </div>
      {!retired&&p.versions.length>1&&!p.missing&&<select aria-label={'回退 '+p.manifest.name} value="" disabled={busy} onChange={event=>onAction('rollback',event.target.value)}><option value="">回退到已安装版本</option>{p.versions.filter((version:any)=>version.digest!==p.active).map((version:any)=><option key={version.digest} value={version.digest}>{version.version}</option>)}</select>}
     </div>}
    </div>
   </div>
  </article>
  {showInfo&&(p.installed||p.software_compatibility)&&<PackageInfoDialog item={p} permissions={permissions} returnFocus={infoTrigger.current} onClose={()=>setShowInfo(false)}/>}
 </>
}

function PackageInfoDialog({item:p,permissions,returnFocus,onClose}:{item:any;permissions:(value:any[])=>ReactNode;returnFocus:HTMLElement|null;onClose:()=>void}){
 const [closing,setClosing]=useState(false),body=useRef<HTMLDivElement>(null);
 const closeCallback=useRef(onClose);closeCallback.current=onClose;
 useEffect(()=>{
  if(!closing)return;
  const timer=window.setTimeout(()=>closeCallback.current(),180);
  return()=>clearTimeout(timer);
 },[closing]);
 function close(){
  if(closing)return;
  if(window.matchMedia('(prefers-reduced-motion: reduce)').matches||body.current?.closest('.motion-paused')){onClose();return}
  setClosing(true);
 }
 return <Modal title="权限与发布信息" wide className={'adapter-dialog package-info-dialog'+(closing?' is-closing':'')} returnFocus={returnFocus} busy={closing} onClose={close}>
  <div className="modal-body" ref={body}>
   <div className="package-info-heading"><h3>{p.manifest.name}</h3><span className={'platform-origin '+(p.official?'official':'third-party')}>{p.official?'官方适配包':'第三方适配包'}</span></div>
   <SoftwareCompatibility value={p.software_compatibility}/>
   {p.manifest.protocol_version===3&&<ConnectorPermissions manifest={p.manifest}/>}
   <dl className="package-info-metadata"><div><dt>适配包版本</dt><dd>{p.manifest.version}</dd></div><div><dt>发布者</dt><dd>{p.manifest.author}</dd></div><div><dt>包内解析方式</dt><dd>{p.manifest.capabilities.join('、')}</dd></div><div><dt>许可证</dt><dd>{p.manifest.license}</dd></div>{p.publisher&&<div className="package-info-full"><dt>发布者指纹</dt><dd className="adapter-fingerprint">{p.publisher}</dd></div>}{p.manifest.source_url&&<div className="package-info-full"><dt>源码地址</dt><dd className="adapter-fingerprint">{p.manifest.source_url}</dd></div>}</dl>
   {(p.manifest.changes||p.manifest.description)&&<div className="package-info-notes"><h3>发布说明</h3><p>{p.manifest.changes||p.manifest.description}</p></div>}
   {!!p.access?.length&&<><h3 className="package-info-permissions-title">数据访问范围</h3>{permissions(p.access)}</>}
  </div>
  <div className="modal-actions"><button className="secondary" disabled={closing} onClick={close}>返回平台卡片</button></div>
 </Modal>
}

import {useId,useLayoutEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowRight,FileUp,Link,LoaderCircle,Plus} from 'lucide-react';
import {Modal} from './Modal';
import {FileDropZone} from './FileDropZone';

type Props={label:string;fileLabel:string;urlLabel:string;accept:string;placeholder?:string;variant?:'button'|'tile';busy:boolean;onFile:(file:File)=>Promise<unknown>;onUrl:(url:string)=>Promise<unknown>;onReady:(value:any,trigger:HTMLElement|null)=>void};
type Mode='choose'|'file'|'url';

export function ImportSource(props:Props){
 const [open,setOpen]=useState(false);
 const trigger=useRef<HTMLButtonElement>(null);
 const tile=props.variant==='tile';
 return <><button type="button" className={'secondary import-source-trigger'+(tile?' platform-import-tile':'')} ref={trigger} aria-label={props.label} aria-haspopup="dialog" disabled={props.busy} onClick={()=>setOpen(true)}><Plus size={tile?28:16} aria-hidden="true"/>{tile?<><strong>{props.label}</strong><span>本地文件 / HTTPS 地址</span></>:props.label}</button>
  {open&&<ImportSourceDialog {...props} trigger={trigger.current} onClose={()=>setOpen(false)} onReady={(value,opener)=>{setOpen(false);props.onReady(value,opener)}}/>}
 </>
}

function ImportSourceDialog({label,fileLabel,urlLabel,accept,placeholder,busy,onFile,onUrl,onReady,trigger,onClose}:Props&{trigger:HTMLElement|null;onClose:()=>void}){
 const [mode,setMode]=useState<Mode>('choose'),[file,setFile]=useState<File|null>(null),[url,setUrl]=useState(''),[checking,setChecking]=useState(false),[error,setError]=useState('');
 const formId=useId(),title=useRef<HTMLHeadingElement>(null),stage=useRef<HTMLDivElement>(null),previous=useRef<Mode>('choose');
 const locked=busy||checking;
 useLayoutEffect(()=>{
  const node=stage.current;
  if(previous.current!==mode)title.current?.focus({preventScroll:true});
  const back=mode==='choose';previous.current=mode;
  if(!node||window.matchMedia('(prefers-reduced-motion: reduce)').matches||node.closest('.motion-paused'))return;
  const animation=node.animate([{opacity:0,transform:`translateX(${back?-12:12}px)`},{opacity:1,transform:'translateX(0)'}],{duration:220,easing:'cubic-bezier(.2,.7,.2,1)'});
  return()=>animation.cancel();
 },[mode]);
 function choose(next:Mode){setError('');if(next==='choose')setFile(null);setMode(next)}
 async function inspect(){
  if(locked||mode==='choose'||(mode==='file'&&!file))return;
  setError('');
  if(mode==='url'){
   try{if(new URL(url.trim()).protocol!=='https:')throw Error()}catch{setError('请输入以 https:// 开头的完整地址。');return}
  }
  setChecking(true);
  try{const value=mode==='file'?await onFile(file!):await onUrl(url.trim());onReady(value,trigger)}catch(e){setError(e instanceof Error?e.message:'检查失败，请重试。')}finally{setChecking(false)}
 }
 return <Modal title={label} returnFocus={trigger} onClose={onClose} busy={locked} className="import-source-dialog">
  <div className="modal-body"><div className="import-source-stage" ref={stage}>
   <div className="import-source-step"><span aria-hidden="true">{mode==='choose'?'01':'02'}</span><h3 ref={title} tabIndex={-1}>{mode==='choose'?'选择导入方式':mode==='file'?'本地导入':'HTTPS 地址导入'}</h3></div>
   {mode==='choose'?<><p className="help">选择一种方式，检查内容后再确认。</p><div className="import-source-options">
    <button type="button" className="import-source-option" aria-label="本地导入" disabled={locked} onClick={()=>choose('file')}><FileUp size={27} aria-hidden="true"/><strong>本地导入</strong><span>选择电脑中的文件</span><ArrowRight size={17} className="import-source-option-arrow" aria-hidden="true"/></button>
    <button type="button" className="import-source-option" aria-label="HTTPS 地址导入" disabled={locked} onClick={()=>choose('url')}><Link size={27} aria-hidden="true"/><strong>HTTPS 地址导入</strong><span>使用开发者提供的下载地址</span><ArrowRight size={17} className="import-source-option-arrow" aria-hidden="true"/></button>
   </div></>:<form id={formId} onSubmit={e=>{e.preventDefault();void inspect()}}>
    <p className="help">{mode==='file'?'选择要导入的文件，检查通过后会显示确认信息。':'粘贴完整的 HTTPS 下载地址，检查通过后会显示确认信息。'}</p>
    {mode==='file'?<FileDropZone label={fileLabel} accept={accept} file={file} disabled={locked} onChange={value=>{setFile(value);setError('')}}/>:<label className="import-source-field">{urlLabel}<input type="url" autoComplete="off" value={url} disabled={locked} placeholder={placeholder||'https://…'} onChange={e=>{setUrl(e.target.value);setError('')}} required/></label>}
   </form>}
   {error&&<p role="alert" className="notice danger">{error}</p>}
   {checking&&<p role="status" className="help import-source-progress"><LoaderCircle size={16} className="spin"/>正在检查，请稍候…</p>}
  </div></div>
  <div className="modal-actions">{mode==='choose'?<button type="button" className="secondary" disabled={locked} onClick={onClose}>取消</button>:<><button type="button" className="secondary import-source-back" disabled={locked} onClick={()=>choose('choose')}><ArrowLeft size={16}/>返回选择</button><button type="submit" form={formId} className="primary" disabled={locked||(mode==='file'?!file:!url.trim())}>{checking?'正在检查…':mode==='file'?'检查文件':'下载并检查'}<ArrowRight size={16}/></button></>}</div>
 </Modal>
}

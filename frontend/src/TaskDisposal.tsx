import {useEffect,useLayoutEffect,useRef,useState,type DragEvent,type PointerEvent} from 'react';
import {ArrowDownRight,Check,GripVertical,Trash2} from 'lucide-react';
import {Modal} from './Modal';
import type {AdapterApi} from './adapterAccounts';
import {TaskLayout} from './taskLayout';
import './assetCleanup.css';
import './taskDisposal.css';

export type TaskLink={id:string;name:string;platform:string;connection:any};
export function disconnectPath(connection:any){return (connection.protocol_version===3?'/connectors/connections/':'/connections/adapters/')+connection.id+'/disconnect'}
const stamp=(value?:string)=>value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'尚未成功核对';

export function useTaskDisposal(links:TaskLink[],api:AdapterApi,onChange:()=>void|Promise<void>,notify:(s:string)=>void){
 const [picker,setPicker]=useState(false),[target,setTarget]=useState<TaskLink|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const [drag,setDrag]=useState<TaskLink|null>(null),[over,setOver]=useState(false),[removing,setRemoving]=useState(''),[removed,setRemoved]=useState<string[]>([]);
 const [leaving,setLeaving]=useState<TaskLink|null>(null),leavingIndex=useRef(0);
 const pending=useRef<TaskLink|null>(null),suppressed=useRef(false),root=useRef<HTMLDivElement>(null),layout=useRef(new TaskLayout());
 const locked=picker||!!target||busy||!!removing;
 const mounted=useRef(true);
 function end(){pending.current=null;setDrag(null);setOver(false)}
 useEffect(()=>{mounted.current=true;window.addEventListener('dragend',end);window.addEventListener('blur',end);return()=>{mounted.current=false;window.removeEventListener('dragend',end);window.removeEventListener('blur',end)}},[]);
 function updateLayout(){const node=root.current;if(node)layout.current.update(node,matchMedia('(prefers-reduced-motion: reduce)').matches||!!node.closest('.motion-paused'))}
 useLayoutEffect(updateLayout);
 useEffect(()=>{
  const observer=new ResizeObserver(updateLayout),preference=matchMedia('(prefers-reduced-motion: reduce)');
  if(root.current)observer.observe(root.current);
  preference.addEventListener('change',updateLayout);
  return()=>{observer.disconnect();preference.removeEventListener('change',updateLayout);layout.current.clear()};
 },[]);
 function select(link:TaskLink){if(link.connection.running||locked)return;setError('');setTarget(link)}
 function bindings(link:TaskLink|undefined){
  if(!link)return {};
  return {draggable:!locked&&!link.connection.running,'aria-describedby':'task-drag-instructions',
   onPointerDownCapture:(e:PointerEvent<HTMLElement>)=>{suppressed.current=!!(e.target as Element).closest('button,a,input,select,textarea')&&!(e.target as Element).closest('[data-task-grip]')},
   onDragStart:(e:DragEvent<HTMLElement>)=>{e.stopPropagation();if(locked||link.connection.running||suppressed.current){e.preventDefault();return}pending.current=link;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('application/x-folio-task','local-selection');setDrag(link)},onDragEnd:end};
 }
 function grip(link:TaskLink|undefined){return link&&<button type="button" className="asset-drag-grip" data-task-grip draggable={!locked&&!link.connection.running} disabled={locked||link.connection.running} title="拖到垃圾桶，或点击删除此连接" aria-label={'删除同步连接 '+link.name} onClick={()=>select(link)}><GripVertical size={16}/></button>}
 function enter(e:DragEvent<HTMLButtonElement>){if(!pending.current)return;e.preventDefault();e.dataTransfer.dropEffect='move';setOver(true)}
 const drop={onDragEnter:enter,onDragOver:enter,onDragLeave:(e:DragEvent<HTMLButtonElement>)=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setOver(false)},onDrop:(e:DragEvent<HTMLButtonElement>)=>{if(!pending.current)return;e.preventDefault();const link=pending.current;end();select(link)}};
 async function remove(){
  if(!target)return;const link=target;setBusy(true);setError('');leavingIndex.current=links.findIndex(l=>l.id===link.id);setLeaving(link);
  try{
   await api(disconnectPath(link.connection),{revision:link.connection.revision});setTarget(null);setPicker(false);setRemoving(link.id);
   const still=matchMedia('(prefers-reduced-motion: reduce)').matches||root.current?.closest('.motion-paused');
   await new Promise(resolve=>setTimeout(resolve,still?0:280));
   if(!mounted.current)return;setRemoved(ids=>[...ids,link.id]);setRemoving('');await onChange();notify('同步连接、计划及专用凭证已删除，已入账持仓和历史保留。');
  }catch(e){if(mounted.current)setError((e as Error).message)}finally{if(mounted.current){setBusy(false);setLeaving(null)}}
 }
 const toolbar=<div className={'asset-trash-slot task-trash '+(drag?'is-dragging ':'')+(over?'is-over':'')}>
  <button className="asset-trash-orb" aria-label="删除同步任务与连接" title="删除同步任务与连接" disabled={locked||!links.length} onClick={()=>{setError('');setPicker(true)}} {...drop}><Trash2 size={23}/></button>
  {drag&&<><button className="asset-trash-orb asset-trash-floating" aria-label="拖到这里删除同步连接" tabIndex={-1} {...drop}><Trash2 size={28}/></button><div className="asset-drop-cue" role="status"><span>{over?<Check size={18}/>:<ArrowDownRight size={18}/>}<strong>{over?'已到位，松开后确认':'把任务卡片拖到垃圾桶'}</strong></span><small>{drag.name} · 已入账持仓保留</small></div></>}
 </div>;
 const feedback=<p className="task-drag-instructions" id="task-drag-instructions"><GripVertical size={14}/>拖动账户任务卡片到垃圾桶；也可点击拖动柄或垃圾桶选择连接。删除前会再次确认，持仓与历史保留。</p>;
 const overlay=<>
  {picker&&!target&&<Modal title="删除同步任务与连接" onClose={()=>setPicker(false)}><div className="modal-body"><p>包含尚未完成首次核对的连接。选择要删除的一项；运行中的任务需先结束或取消。</p><div className="task-delete-list">{links.filter(l=>!removed.includes(l.id)).map(link=><button key={link.id} className="secondary" disabled={link.connection.running} onClick={()=>{setPicker(false);setTarget(link);setError('')}}><span><strong>{link.platform} · {link.name}</strong><small>连接 {link.id.slice(-6)} · 最近成功：{stamp(link.connection.state?.last_success)}</small></span><Trash2 size={16}/></button>)}</div></div><div className="modal-actions"><button className="secondary" onClick={()=>setPicker(false)}>关闭</button></div></Modal>}
  {target&&<Modal title="删除此同步连接？" busy={busy} onClose={()=>setTarget(null)}><div className="modal-body"><h3>{target.platform} · {target.name}</h3><p>连接 {target.id.slice(-6)} · 最近成功：{stamp(target.connection.state?.last_success)}</p><p>将删除这条连接、同步任务、自动计划和专用凭证。之后需要同步时，可重新配置。</p><p className="notice">本地账户、已入账持仓、成本、导入历史与共用邮箱登录均保留；其他连接不受影响。</p>{error&&<p className="notice danger" role="alert">{error}</p>}</div><div className="modal-actions"><button className="secondary" disabled={busy} onClick={()=>setTarget(null)}>取消</button><button className="primary import-delete" disabled={busy} onClick={()=>void remove()}><Trash2 size={16}/>{busy?'正在删除…':'确认删除连接'}</button></div></Modal>}
 </>;
 return {root,toolbar,feedback,overlay,bindings,grip,removing,removed,leaving,leavingIndex:leavingIndex.current};
}

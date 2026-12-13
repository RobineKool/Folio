import {useEffect,useRef,useState,type DragEvent,type PointerEvent} from 'react';
import {ArrowDownRight,Check,GripVertical,Trash2,Undo2} from 'lucide-react';
import {AssetCleanup,type CleanupServices} from './AssetCleanup';
import {selectDraggedAssets,type AssetSelection,type SelectableAsset} from './assetSelection';

/** Only an in-memory selection from this component is accepted as a drop. */
export function useAssetDisposal(services:CleanupServices|undefined,motion:boolean){
 const [dialog,setDialog]=useState<{selection?:AssetSelection}|null>(null),[drag,setDrag]=useState<AssetSelection|null>(null),[over,setOver]=useState(false);
 const [removing,setRemoving]=useState<string[]>([]),[lastRemoved,setLastRemoved]=useState<string[]>([]),[undoing,setUndoing]=useState(false);
 const [status,setStatus]=useState('');
 const pending=useRef<AssetSelection|null>(null),suppressDrag=useRef(false),ghost=useRef<HTMLDivElement>(null),ghostLabel=useRef<HTMLSpanElement>(null);
 const timer=useRef<ReturnType<typeof setTimeout>|null>(null),mounted=useRef(true);
 const locked=!!dialog||!!removing.length||undoing;
 function end(){pending.current=null;setDrag(null);setOver(false)}
 useEffect(()=>{mounted.current=true;window.addEventListener('dragend',end);window.addEventListener('blur',end);return()=>{mounted.current=false;window.removeEventListener('dragend',end);window.removeEventListener('blur',end);if(timer.current)clearTimeout(timer.current)}},[]);
 function valid(selection:AssetSelection){
  if(!selection.holdings.length)return false;
  if(selection.holdings.length>1000){services?.notify('此分组超过 1000 项，请在管理面板中分批选择。');return false}
  return true;
 }
 function openSelection(selection:AssetSelection){if(!services||locked||!valid(selection))return;setDialog({selection})}
 function bindings(label:string,rows:SelectableAsset[]){
  const selection=selectDraggedAssets(label,rows),enabled=!!services&&selection.holdings.length>0&&!locked;
  return {
   draggable:enabled,
   'aria-describedby':enabled?'asset-drag-instructions':undefined,
   onPointerDownCapture:(e:PointerEvent<HTMLElement>)=>{const target=e.target as Element;suppressDrag.current=!!target.closest('button,a,input,select,textarea,[contenteditable="true"]')&&!target.closest('[data-asset-grip]')},
   onDragStart:(e:DragEvent<HTMLElement>)=>{
    e.stopPropagation();
    if(!enabled||suppressDrag.current||!valid(selection)){e.preventDefault();return}
    pending.current=selection;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('application/x-folio-assets','local-selection');
    if(ghost.current&&ghostLabel.current){ghostLabel.current.textContent=`${selection.label} · ${selection.holdings.length} 项资产`;e.dataTransfer.setDragImage(ghost.current,24,24)}
    setDrag(selection);setStatus('');
   },
   onDragEnd:end,
  };
 }
 function grip(label:string,rows:SelectableAsset[]){
  if(!services||!selectDraggedAssets(label,rows).holdings.length)return null;
  return <button type="button" className="asset-drag-grip" data-asset-grip draggable={!locked} disabled={locked} aria-label={'选择移除 '+label} title="拖到垃圾桶，或点击选择移除" onClick={e=>{e.preventDefault();e.stopPropagation();openSelection(selectDraggedAssets(label,rows))}}><GripVertical size={16}/></button>;
 }
 function overTarget(e:DragEvent<HTMLButtonElement>){if(!pending.current)return;e.preventDefault();e.dataTransfer.dropEffect='move';setOver(true)}
 function drop(e:DragEvent<HTMLButtonElement>){
  if(!pending.current)return;e.preventDefault();e.stopPropagation();const selection=pending.current;end();openSelection(selection);
 }
 async function changed(ids:string[],platforms:string[]=[]){
  if(!services)return;
  if(!ids.length&&!platforms.length){setLastRemoved([]);setStatus('资产已恢复');await services.refresh();return}
  // Platform restoration can also restore earlier exclusions; only offer exact undo for selected assets.
  setRemoving(ids);setLastRemoved(platforms.length?[]:ids);setStatus(platforms.length?`已移除 ${platforms.length} 个平台（含负债），可在“已移除”中恢复`:`已移除 ${ids.length} 项资产`);
  const animate=motion&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  timer.current=setTimeout(()=>{void Promise.resolve(services.refresh()).finally(()=>{if(mounted.current)setRemoving([])})},animate?320:0);
 }
 async function undo(){
  if(!services||undoing)return;setUndoing(true);
  try{
   const inventory=await services.api('/assets/manage');
   const refs=inventory.flatMap((s:{snapshot_id:string;holdings:{id:string;removed:boolean}[]})=>s.holdings.filter(h=>h.removed&&lastRemoved.includes(h.id)).map(h=>({id:h.id,snapshot_id:s.snapshot_id})));
   if(refs.length)await services.api('/assets/visibility',{action:'restore',holdings:refs});
   await services.refresh();setLastRemoved([]);
   const message=refs.length?'资产已恢复，已重新计入统计':'所选资产已更新或恢复，请在管理面板查看。';setStatus(message);services.notify(message);
  }catch(e){services.notify((e as Error).message)}finally{if(mounted.current)setUndoing(false)}
 }
 const dropTarget={onDragEnter:overTarget,onDragOver:overTarget,onDragLeave:(e:DragEvent<HTMLButtonElement>)=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setOver(false)},onDrop:drop};
 const toolbar=services&&<div className={'asset-trash-slot '+(drag?'is-dragging ':'')+(over?'is-over ':'')+(motion?'':'cleanup-still')}>
  <button type="button" className="asset-trash-orb" aria-label="删除与管理资产" title="删除 / 恢复资产，或删除同步" disabled={locked} onClick={()=>setDialog({})} {...dropTarget}><Trash2 size={24}/></button>
  <span className="asset-trash-tooltip">删除与管理资产</span>
  {drag&&<><button type="button" className="asset-trash-orb asset-trash-floating" aria-label="拖放到这里，选择移除资产" tabIndex={-1} {...dropTarget}><Trash2 size={30}/></button><div className="asset-drop-cue" role="status"><span>{over?<Check size={18}/>:<ArrowDownRight size={18}/>}<strong>{over?'松开，确认移除':'把资产拖到这里'}</strong></span><small>{drag.label} · {drag.holdings.length} 项 · 可恢复</small></div></>}
 </div>;
 const feedback=services&&<>
  <p id="asset-drag-instructions" className="asset-drag-instructions"><GripVertical size={13}/>拖动标的、分组或平台标题到垃圾桶；也可点击拖动柄选择移除。</p>
  {status&&<div className="asset-disposal-status" role="status"><Check size={16}/><span>{status}</span>{lastRemoved.length>0&&<button className="text-button" disabled={undoing||!!removing.length} onClick={()=>void undo()}><Undo2 size={14}/>{undoing?'正在恢复…':'撤销移除'}</button>}</div>}
 </>;
 const overlay=services&&<>
  <div ref={ghost} className="asset-drag-ghost" aria-hidden="true"><GripVertical size={18}/><span ref={ghostLabel}/><Trash2 size={17}/></div>
  {dialog&&<AssetCleanup services={services} initialSelection={dialog.selection} motion={motion} onClose={()=>setDialog(null)} onAssetsChange={(ids,platforms)=>void changed(ids,platforms)}/>}
 </>;
 return {toolbar,feedback,overlay,bindings,grip,removing,dragging:!!drag};
}

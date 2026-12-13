import {useEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowUpRight,Layers3,Unplug} from 'lucide-react';
import {Modal} from './Modal';
import {AssetManagerPanel} from './AssetManager';
import {ImportHistory} from './ImportHistory';
import type {AssetSelection} from './assetSelection';
import './assetCleanup.css';

export type CleanupServices={api:(path:string,body?:unknown,method?:string)=>Promise<any>;refresh:()=>void|Promise<void>;notify:(text:string)=>void;sourceNames:Record<string,string>};
type Mode='choose'|'assets'|'imports';

export function CleanupChoices({onSelect}:{onSelect:(mode:'assets'|'imports')=>void}){
 return <div className="cleanup-choices">
  <p className="cleanup-intro">整理你的持仓，从这里开始。</p>
  <button className="cleanup-choice" onClick={()=>onSelect('assets')}><span className="cleanup-choice-icon"><Layers3 size={27}/></span><span><small>01 / PORTFOLIO</small><strong>我想要删除或恢复资产</strong><p>管理标的与平台是否计入总资产，移除后随时恢复。</p></span><ArrowUpRight size={22}/></button>
  <button className="cleanup-choice" onClick={()=>onSelect('imports')}><span className="cleanup-choice-icon"><Unplug size={27}/></span><span><small>02 / CONNECTIONS</small><strong>我想要删除同步</strong><p>撤销导入记录，或清理连接、专用凭证及历次同步。</p></span><ArrowUpRight size={22}/></button>
  <p className="cleanup-tip">也可以把标的、分组或平台标题拖到红色垃圾桶，直接选择要移除的资产。</p>
 </div>;
}

export function AssetCleanup({services,onClose,onAssetsChange,initialSelection,motion=true}:{services:CleanupServices;onClose:()=>void;onAssetsChange:(ids:string[],platforms?:string[])=>void;initialSelection?:AssetSelection;motion?:boolean}){
 const [mode,setMode]=useState<Mode>(initialSelection?'assets':'choose'),[busy,setBusy]=useState(false),[closing,setClosing]=useState(false);
 const [selection,setSelection]=useState(initialSelection);
 const stage=useRef<HTMLDivElement>(null),closeTimer=useRef<ReturnType<typeof setTimeout>|null>(null);
 useEffect(()=>()=>{if(closeTimer.current)clearTimeout(closeTimer.current)},[]);
 useEffect(()=>{stage.current?.focus()},[mode]);
 function close(){if(busy||closing)return;const animate=motion&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches;if(!animate){onClose();return}setClosing(true);closeTimer.current=setTimeout(onClose,170)}
 function back(){if(busy)return;setSelection(undefined);setMode('choose')}
 function changed(ids:string[]=[],platforms:string[]=[]){
  onAssetsChange(ids,platforms);
  if(selection&&ids.length){onClose();services.notify(`已移除 ${ids.length} 项资产，可在垃圾桶中恢复`)}
 }
 return <Modal title={mode==='choose'?'整理资产与同步':mode==='assets'?'管理资产':'导入管理'} wide busy={busy||closing} onClose={close} className={'cleanup-dialog '+(mode==='assets'?'asset-manager ':'')+(motion?'':'cleanup-still ')+(closing?'is-closing':'')}>
  {mode!=='choose'&&<nav className="cleanup-nav" aria-label="资产管理导航"><button className="text-button" disabled={busy||closing} onClick={back}><ArrowLeft size={15}/>返回操作选择</button><span>{mode==='assets'?'删除 / 恢复资产':'删除同步 / 撤销导入'}</span></nav>}
  <div className="cleanup-stage-viewport"><div key={mode} ref={stage} tabIndex={-1} className="cleanup-stage">
   {mode==='choose'?<CleanupChoices onSelect={setMode}/>:mode==='assets'?<AssetManagerPanel api={services.api} onClose={close} onChange={changed} onBusyChange={setBusy} initialSelection={selection}/>:<div className="cleanup-imports"><ImportHistory api={services.api} refresh={()=>void services.refresh()} notify={services.notify} sourceNames={services.sourceNames}/></div>}
  </div></div>
 </Modal>;
}

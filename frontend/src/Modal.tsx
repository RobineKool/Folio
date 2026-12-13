import {useEffect,useId,useRef} from 'react';
import {createPortal} from 'react-dom';
import type {ReactNode} from 'react';
import {X} from 'lucide-react';

export function Modal({title,children,onClose,wide=false,busy=false,className='',returnFocus,embedded=false}:{title:string;children:ReactNode;onClose:()=>void;wide?:boolean;busy?:boolean;className?:string;returnFocus?:HTMLElement|null;embedded?:boolean}){
 const ref=useRef<HTMLDialogElement>(null),titleId=useId();
 useEffect(()=>{if(embedded)return;const dialog=ref.current,trigger=returnFocus||document.activeElement as HTMLElement|null;dialog?.showModal();return()=>{dialog?.close();if(!trigger?.isConnected)return;trigger.focus({preventScroll:true});if(trigger.matches(':disabled')){const observer=new MutationObserver(()=>{if(!trigger.matches(':disabled')){observer.disconnect();if(document.activeElement===document.body)trigger.focus({preventScroll:true})}});observer.observe(trigger,{attributes:true,attributeFilter:['disabled']});window.setTimeout(()=>observer.disconnect(),2000)}}},[]);
 if(embedded)return <div className="embedded-connection" aria-busy={busy}>{children}</div>;
 const dialog=<dialog className={`modal ${wide?'wide':''} ${className}`} aria-labelledby={titleId} aria-busy={busy} ref={ref} onCancel={e=>{e.preventDefault();if(!busy)onClose()}}><div className="modal-head"><div><span className="eyebrow">持仓簿 / 本地管理</span><h2 id={titleId}>{title}</h2></div><button className="icon-button" disabled={busy} onClick={onClose} aria-label="关闭"><X size={20}/></button></div>{children}</dialog>;
 // Native dialogs still inherit ancestor CSS zoom in the top layer. Mount
 // outside the deep-sea stage so the dialog's own scale is applied only once.
 return typeof document!=='undefined'&&document.documentElement.classList.contains('abyss-ui')?createPortal(dialog,document.body):dialog;
}

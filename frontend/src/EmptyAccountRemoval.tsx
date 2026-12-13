import {useRef,useState,type DragEvent} from 'react';
import {GripVertical,LoaderCircle,Trash2} from 'lucide-react';
import {Modal} from './Modal';
import type {AdapterApi} from './adapterAccounts';
import './assetCleanup.css';

export function emptyAccountCandidates(accounts:any[],connections:any[]){
 return accounts.filter(a=>!a.has_imports&&!Object.keys(a).some(k=>k.startsWith('connector_migration')||k==='connector_account_alias')&&!connections.some(c=>c.account_id===a.id&&c.running));
}
export function useEmptyAccountRemoval(accounts:any[],connections:any[],api:AdapterApi|undefined,onChange:()=>void|Promise<void>){
 const [target,setTarget]=useState<any>(null),[plan,setPlan]=useState<any>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 const [drag,setDrag]=useState('');
 const pending=useRef<any>(null),sequence=useRef(0),opener=useRef<HTMLElement|null>(null);
 const candidates=emptyAccountCandidates(accounts,connections);
 function close(){sequence.current++;setTarget(null);setPlan(null);setError('');setBusy(false)}
 async function select(account:any){
  if(!api||busy)return;opener.current=document.activeElement as HTMLElement;setTarget(account);setPlan(null);setError('');setMessage('');setBusy(true);
  const ticket=++sequence.current;
  try{const value=await api('/accounts/'+account.id+'/removal');if(ticket===sequence.current)setPlan(value)}
  catch(e){if(ticket===sequence.current)setError((e as Error).message)}finally{if(ticket===sequence.current)setBusy(false)}
 }
 async function remove(){
  if(!api||!target||!plan||busy)return;setBusy(true);setError('');
  try{await api('/accounts/'+target.id+'/remove',{revision:plan.revision});setTarget(null);setPlan(null);await onChange();setMessage('未导入账户、未完成的连接及专用凭证已删除，其他账户不变。')}
  catch(e){setError((e as Error).message);setPlan(null)}finally{setBusy(false)}
 }
 function end(){pending.current=null;setDrag('')}
 function bindings(account:any){
  if(!api||!candidates.some(a=>a.id===account.id))return {};
  return {draggable:!busy&&!target,'aria-describedby':'empty-account-drag',onDragStart:(e:DragEvent<HTMLElement>)=>{
   if(busy||target||(e.target as Element).closest('button,a,input,select')&&!(e.target as Element).closest('[data-account-grip]')){e.preventDefault();return}
   pending.current=account;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('application/x-folio-empty-account','local-selection');setDrag(account.name);
  },onDragEnd:end};
 }
 const grip=(account:any)=>api&&candidates.some(a=>a.id===account.id)&&<span className="account-drag-grip" data-account-grip draggable={!busy&&!target} aria-label={'拖动未导入账户 '+account.name+' 到垃圾桶'} title="拖到账户区垃圾桶删除"><GripVertical size={17}/></span>;
 const toolbar=api&&candidates.length>0&&<div className={'asset-trash-slot '+(drag?'is-dragging':'')}><div className="asset-trash-orb" role="region" title="将未导入账户拖到这里删除" aria-label="未导入账户删除投放区" aria-disabled={busy||!!target} onDragOver={e=>{if(pending.current&&!busy&&!target){e.preventDefault();e.dataTransfer.dropEffect='move'}}} onDrop={e=>{if(!pending.current||busy||target)return;e.preventDefault();const a=pending.current;end();void select(a)}}><Trash2 size={23}/></div></div>;
 const overlay=<>{target&&<Modal title="删除未导入账户？" busy={busy} returnFocus={opener.current} onClose={close}><div className="modal-body"><h3>{target.name}</h3>
   {busy&&!plan&&<p role="status"><LoaderCircle className="spin" size={16}/> 正在核对账户和连接…</p>}
   {plan&&<><p>将删除此本地空账户、{plan.connections} 条未完成的连接、{plan.credentials} 组专用凭证及 {plan.diagnostic_records} 条未成功的读取记录。</p><p className="notice">已有持仓或导入历史的账户不能从此入口删除。其他账户、适配包及共用邮箱登录保留。</p></>}
   {error&&<p className="notice danger" role="alert">{error}</p>}</div><div className="modal-actions"><button className="secondary" disabled={busy} onClick={close}>取消</button>{!plan&&!busy&&<button className="secondary" onClick={()=>void select(target)}>重新核对</button>}<button className="primary import-delete" disabled={busy||!plan} onClick={()=>void remove()}><Trash2 size={15}/>确认删除空账户</button></div></Modal>}
 </>;
 return {bindings,grip,toolbar,overlay,feedback:api&&<>{message&&<p role="status" className="notice">{message}</p>}{candidates.length>0&&<p className="help" id="empty-account-drag">拖动未导入账户左上角的拖动柄到垃圾桶；删除前会核对并确认范围。</p>}</>};
}

import {useEffect,useRef,useState} from 'react';

type Api=(path:string,body?:unknown,method?:string)=>Promise<any>;
export function QuoteApprovalDialog({data,api,onClose,onUpdate}:{data:any;api:Api;onClose:()=>void;onUpdate:()=>void}){
 const ref=useRef<HTMLDialogElement>(null),[selected,setSelected]=useState<string[]>(data.items.map((v:any)=>v.id)),[busy,setBusy]=useState(false),[error,setError]=useState('');
 useEffect(()=>{ref.current?.showModal();return()=>ref.current?.close()},[]);
 async function approve(){setBusy(true);setError('');try{await api('/market/approvals',{revision:data.revision,selected});onUpdate()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 return <dialog className="modal quote-approval-modal" ref={ref} onCancel={e=>{e.preventDefault();if(!busy)onClose()}}><div className="modal-head"><h2>公开行情授权</h2><button className="icon-button" aria-label="关闭" disabled={busy} onClick={onClose}>×</button></div><div className="modal-body">
  <p>以下已导入标的尚未授权公开行情。允许后，仅向行情来源发送标的代码，用于价格与历史波动；不发送账户名称、数量、成本或 API 凭证。授权不会改变持仓数量或补全成本。</p>
  <p className="help">理财通网页基金和盈立桌面美股可授权查询历史行情。持仓市值沿用平台金额。按历史波动分级需要至少 60 个有效日收益，美股需在“行情与风险设置”启用 Yahoo。</p>
  {data.items.map((v:any)=><label className="checkbox" key={v.id}><input type="checkbox" disabled={busy} checked={selected.includes(v.id)} onChange={e=>setSelected(old=>e.target.checked?[...old,v.id]:old.filter(id=>id!==v.id))}/>{v.symbol} · {v.account}</label>)}
  {error&&<div className="notice danger">{error}</div>}
 </div><div className="modal-actions"><button className="secondary" disabled={busy} onClick={onClose}>取消</button><button className="secondary" disabled={busy} onClick={onUpdate}>仅更新已授权标的</button><button className="primary" disabled={busy||!selected.length} onClick={()=>void approve()}>授权所选并更新价格</button></div></dialog>;
}

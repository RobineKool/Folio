// Classic 导入持仓 dialog (manual rows or CSV, preview, then save), shared by both interfaces.
import {useEffect, useRef, useState} from 'react';
import {ArrowDownToLine, Check, CircleHelp, Layers, LoaderCircle, Plus, X} from 'lucide-react';
import {Modal} from './Modal';
import {UploadDropzone} from './UploadDropzone';
import {categories, platform, risks} from './portfolioGrouping';

import './importReview.css';

type Api=(path:string,body?:unknown,method?:string)=>Promise<any>;
const fmt=(n:string|number|null|undefined,digits=2)=>n===null||n===undefined?'—':Number(n).toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});
const localInput=()=>{const d=new Date();return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16)};
function Tag({risk}:{risk:string}){return <span className={'tag '+risk}><span/>{risks[risk]}</span>}

const blankRow=()=>({symbol:'',name:'',category:'money_fund',risk:'unclassified',currency:'CNY',quantity:'',price:'',value:'',cost:''});
export function ImportModal({api,names,onClose,onDone,onAdapters}:{api:Api;names:Record<string,string>;onClose:()=>void;onDone:(title:string, detail:string)=>void;onAdapters:()=>void}){
 const [tab,setTab]=useState('manual'),[file,setFile]=useState<File|null>(null),[source]=useState('manual'),[account,setAccount]=useState('其他平台'),[asOf,setAsOf]=useState(localInput()),[inputRows,setRows]=useState([blankRow()]),[preview,setPreview]=useState<any>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const [accountId,setAccountId]=useState(''),[partitionId,setPartitionId]=useState('holdings'),[accountList,setAccountList]=useState<any[]>([]);
 useEffect(()=>{void api('/accounts').then(setAccountList).catch(()=>{})},[]);
 const targetAccount=accountList.find(a=>a.id===accountId);
 const snapshot=preview?.snapshot;
 const previewAccount=accountList.find(a=>a.id===snapshot?.account_id)?.name || snapshot?.account;
 const previewSource=snapshot && (names[snapshot.source] || platform(snapshot.platform_id || snapshot.source));
 const headingRef=useRef<HTMLHeadingElement>(null);
 useEffect(()=>{if(preview)headingRef.current?.focus()},[preview]);
 function edit(i:number,k:string,v:string){setRows(rows=>rows.map((r,j)=>j===i?{...r,[k]:v}:r))}
 async function read(){setError('');setBusy(true);try{
  if(tab==='csv'){if(!file)throw new Error('请选择 CSV 文件。');const body=new FormData();body.append('file',file);body.append('source',source);body.append('account',account);body.append('as_of',new Date(asOf).toISOString());if(accountId){body.append('account_id',accountId);body.append('partition_id',partitionId)}setPreview(await api('/import/csv',body))}
  else {const holdings=inputRows.map(r=>({...r,name:r.name||r.symbol,quantity:r.quantity||'0',price:r.price||null,value:r.value||null,cost:r.cost||null}));if(holdings.some(r=>!r.symbol))throw new Error('请填写每行的标的代码。');setPreview(await api('/import/manual',{source,account,account_id:accountId||null,partition_id:partitionId,as_of:new Date(asOf).toISOString(),holdings}))}
 }catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function commit(){
  setBusy(true);
  setError('');
  try {
   const result=await api('/import/commit/'+preview.preview_id,{});
   onDone(result.duplicate ? '这份快照已导入' : '持仓已保存',
    `${previewAccount} · ${snapshot.holdings.length} 项持仓${result.duplicate ? '，已跳过重复记录' : ''}`);
  } catch(e){setError((e as Error).message)} finally{setBusy(false)}
 }
 return <Modal title={preview?'核对导入结果':'导入持仓'} onClose={onClose} busy={busy} wide className={preview?"import-review-dialog":""}><div className="modal-body">{!preview?<><div className="notice"><span>平台 PDF、API、网页和桌面读取，请在对应账户向导中选择方式并核对。</span><button className="text-button" onClick={onAdapters}>管理平台与适配包</button></div><div className="tabs">{[['manual','手动录入'],['csv','CSV 导入']].map(([k,n])=><button key={k} className={tab===k?'active':''} onClick={()=>{setTab(k);setFile(null);setError('')}}>{n}</button>)}</div><div className="form-grid"><label>更新已有账户（可与 PDF / API 共用）<select value={accountId} onChange={e=>{setAccountId(e.target.value);const selected=accountList.find(a=>a.id===e.target.value);if(selected){setAccount(selected.name);setPartitionId(selected.partitions[0])}else{setAccount('其他平台');setPartitionId('holdings')}}}><option value="">创建 / 使用下方平台名称</option>{accountList.filter(a=>a.platform_id!=='cash').map(a=><option key={a.id} value={a.id}>{a.name} · {a.platform_name||platform(a.platform_id)}</option>)}</select></label>{accountId&&<label>分区<select value={partitionId} onChange={e=>setPartitionId(e.target.value)}>{targetAccount?.partitions.map((p:string)=><option key={p} value={p}>{targetAccount.partition_labels?.[p]||p}</option>)}</select></label>}</div><div className="form-grid three"><label>平台{targetAccount?<input readOnly value={targetAccount.platform_name||platform(targetAccount.platform_id)}/>:<select value={source}><option value="manual">其他平台</option></select>}</label><label>账户名称<input disabled={!!accountId} value={account} onChange={e=>setAccount(e.target.value)}/></label><label>持仓时间（本地时区）<input type="datetime-local" value={asOf} onChange={e=>setAsOf(e.target.value)}/></label></div><div className="notice"><CircleHelp size={17}/>每次录入该账户的完整持仓快照，会保留历史并以较新的快照作为当前持仓。货币基金请同时更新收益带来的份额变化。</div>{tab==='csv'?<><UploadDropzone key="csv" kind="csv" file={file} title="选择 UTF-8 CSV 文件" hint="保留英文列名与类型代码" disabled={busy} onSelect={selected=>{setFile(selected);setError('')}} onError={setError}/><a className="text-button" href="/api/import/template" download><ArrowDownToLine size={16}/>下载空白模板</a><p className="help">列名：symbol / name / category / risk / currency / quantity / price / value / cost。quantity 为份额，cost 为剩余总成本。price 或 value 至少提供一个才能估值。</p><details><summary>查看类型与风险代码</summary><p className="help">{Object.entries(categories).map(([k,v])=>`${v}：${k}`).join('；')}。风险：low / medium / high / unclassified。</p></details></>:<><div className="entry-table"><table><thead><tr><th>代码 / 名称</th><th>类型 / 风险</th><th>币种 / 数量</th><th>单价 / 市值</th><th>总成本（选填）</th><th/></tr></thead><tbody>{inputRows.map((r,i)=><tr key={i}><td><input placeholder="基金代码 / AAPL" value={r.symbol} onChange={e=>edit(i,'symbol',e.target.value)}/><input placeholder="名称" value={r.name} onChange={e=>edit(i,'name',e.target.value)}/></td><td><select value={r.category} onChange={e=>edit(i,'category',e.target.value)}>{Object.entries(categories).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select><select value={r.risk} onChange={e=>edit(i,'risk',e.target.value)}>{Object.entries(risks).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></td><td><select value={r.currency} onChange={e=>edit(i,'currency',e.target.value)}>{['CNY','USD','HKD','SGD'].map(c=><option key={c}>{c}</option>)}</select><input type="number" min="0" step="any" placeholder="数量" value={r.quantity} onChange={e=>edit(i,'quantity',e.target.value)}/></td><td><input type="number" min="0" step="any" placeholder="单价 / 净值" value={r.price} onChange={e=>edit(i,'price',e.target.value)}/><input type="number" min="0" step="any" placeholder="市值（可覆盖计算）" value={r.value} onChange={e=>edit(i,'value',e.target.value)}/></td><td><input type="number" min="0" step="any" placeholder="未知请留空" value={r.cost} onChange={e=>edit(i,'cost',e.target.value)}/></td><td><button className="icon-button" disabled={inputRows.length===1} onClick={()=>setRows(rows=>rows.filter((_,j)=>j!==i))} aria-label="删除行"><X size={16}/></button></td></tr>)}</tbody></table></div><button className="text-button" onClick={()=>setRows([...inputRows,blankRow()])}><Plus size={16}/>添加一项持仓</button><p className="help">只有金额时可将数量填 1、市值填总额；有实际份额时填写份额与最新净值。平台支持的其他读取方式可在账户配置向导中选择。</p></>}</>:<>
  <div className="preview-heading import-review-summary">
   <span className="import-review-icon" aria-hidden="true"><Layers size={22}/></span>
   <div className="import-review-account">
    <h3 ref={headingRef} tabIndex={-1}>{previewAccount}</h3>
    <p>{previewSource !== previewAccount && <>{previewSource} · </>}截至 <time dateTime={snapshot.as_of}>{new Date(snapshot.as_of).toLocaleString('zh-CN',{hour12:false})}</time></p>
   </div>
   <span className="import-review-state" role="status"><Check size={14} aria-hidden="true"/>解析完成 · 待保存</span>
  </div>
  {snapshot.warnings.length>0 && <div className="notice preview-notes"><ul>{snapshot.warnings.map((w:string,i:number)=><li key={i}>{w}</li>)}</ul></div>}
  <div className="import-review-list">
   <div className="import-review-list-head"><strong>持仓明细</strong><span>{snapshot.holdings.length} 项</span></div>
   <div className="table-wrap preview-table import-review-table"><table aria-label="待保存的持仓明细">
    <thead><tr><th>标的</th><th>类型</th><th className="num">持有数量</th><th className="num">市值（原币）</th><th>风险</th></tr></thead>
    <tbody>{snapshot.holdings.map((h:any,i:number)=><tr key={i}>
     <td className="import-review-asset"><strong>{h.name}</strong>{h.name!==h.symbol && <small>{h.symbol}</small>}</td>
     <td className="import-review-type">{categories[h.category]}</td>
     <td className="num"><span className="import-review-mobile-label" aria-hidden="true">持有数量</span>{fmt(h.quantity,6)}</td>
     <td className="num"><span className="import-review-mobile-label" aria-hidden="true">市值（原币）</span>{fmt(h.value)} {h.currency}</td>
     <td className="import-review-risk"><Tag risk={h.risk}/></td>
    </tr>)}</tbody>
   </table></div>
  </div>
  {preview.snapshot.summary?.net&&<div className="preview-total">结单净资产 <strong>{fmt(preview.snapshot.summary.net)} {preview.snapshot.summary.currency}</strong></div>}{preview.snapshot.summary?.total!=null&&<div className="preview-total">证明基金资产合计 <strong>{fmt(preview.snapshot.summary.total)} {preview.snapshot.summary.currency}</strong></div>}<p className="help">请核对平台、账户、截止时间、数量与金额。较旧快照只加入历史，不覆盖更新的持仓；同一文件重复导入不重复统计。</p></>}{error&&<div className="notice danger">{error}</div>}</div><div className="modal-actions"><button className="secondary" disabled={busy} onClick={preview?()=>{setPreview(null);setError('')}:onClose}>{preview?'返回修改':'取消'}</button><button className="primary" disabled={busy} onClick={preview?commit:read}>{busy?<LoaderCircle size={17} className="spin"/>:<Check size={17}/>} {busy?(preview?'正在保存…':'正在解析…'):preview?'确认并保存':'预览导入结果'}</button></div></Modal>;
}

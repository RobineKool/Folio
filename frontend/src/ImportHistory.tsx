import {useEffect, useState} from 'react';
import {Database, LoaderCircle, RefreshCw, Trash2, Undo2} from 'lucide-react';
import {Modal} from './Modal';

type Api = (path:string, body?:unknown, method?:string)=>Promise<any>;
export type RemovalTarget = {snapshot_id?:string; desktop?:boolean; builtin?:'binance'|'licaitong_web'|'usmart_desktop_cash'; connection_id?:string; adapter_id?:string};
type ConnectionGroup = {target:RemovalTarget; name:string; count:number; accounts:string[]; connected:boolean};
type ImportRow = {id:string; source:string; account:string; account_id:string; partition_id?:string; method:string; as_of:string; fetched_at:string; holding_count:number; current:boolean; desktop:boolean};
type Plan = {revision:string; count:number; holding_count:number; accounts:string[]; selected?:ImportRow[]; remaining:ImportRow[]; desktop:boolean; disconnect?:boolean; connection_name?:string; connection_notes?:string[]; observation_count:number; paused_jobs:string[];adapter_cleanup?:boolean;account_count?:number;connection_count?:number};
const date = (s:string)=>new Date(s).toLocaleString('zh-CN',{hour12:false});
const methods:Record<string,string> = {desktop:'盈立 SG 桌面',web:'理财通网页',api:'API 同步',reconstructed:'API 流水推算',statement:'结单',certificate:'资产证明',pdf:'PDF',csv:'CSV',manual:'手动导入',adapter:'适配包'};
const method = (row:ImportRow)=>methods[row.method]||row.method;
const partitions:Record<string,string> = {fund:'资金账户',unified:'统一交易账户',earn_flexible:'活期理财',earn_onchain:'链上质押',desktop_us_stocks:'旧版桌面读取',desktop_us_equities:'桌面美股',desktop_usd_cash:'桌面美元现金'};
const partition = (row:ImportRow)=>row.partition_id&&row.partition_id!=='holdings'?' · '+(partitions[row.partition_id]||row.partition_id):'';

export function RemovalSummary({plan}:{plan:Plan}) {
  return <div className="import-removal-summary">
    {plan.connection_name&&<p><strong>{plan.connection_name}</strong></p>}
    {plan.adapter_cleanup&&<div className="notice warning">将清除本平台 {plan.account_count} 个本地账户、{plan.connection_count} 个连接及其专用凭证。适配包及其启用状态保留。此操作无法直接撤销。</div>}
    {plan.selected?.map(row=><p key={row.id}><strong>{row.account}{partition(row)} · {method(row)}</strong><br/>持仓时间：{date(row.as_of)}<br/>导入时间：{date(row.fetched_at)}</p>)}
    <p>将永久删除 <strong>{plan.count}</strong> 条导入记录（共 {plan.holding_count} 条持仓明细），涉及：{plan.accounts.join('、')||plan.connection_name||'所选连接'}。</p>
    <h3>删除后的持仓来源</h3>
    {plan.remaining.length?<ul className="import-removal-results">{plan.remaining.map(row=><li key={row.id}><strong>{row.account}{partition(row)}</strong><span>{method(row)} · {date(row.as_of)} · {row.holding_count} 项持仓</span></li>)}</ul>:<p>这些账户将不再有已导入的持仓；其他账户不受影响。</p>}
    {plan.accounts.filter(account=>!plan.remaining.some(row=>row.account===account)).length>0&&plan.remaining.length>0&&<p>无剩余持仓：{plan.accounts.filter(account=>!plan.remaining.some(row=>row.account===account)).join('、')}。</p>}
    {plan.connection_notes?.length?plan.connection_notes.map(note=><p key={note}>{note}</p>):plan.desktop?<p>桌面关联和自动同步计划也会删除。原有结单、现金及其他来源的记录继续保留；可随时重新关联。</p>:plan.paused_jobs.length>0&&<p>相关自动同步将暂停。确认回退结果后，可在同步任务中重新开启计划。</p>}
    {plan.disconnect&&!plan.adapter_cleanup&&<p>其余可能更新相同账户分区的自动计划会暂停，核对剩余持仓后可重新开启。</p>}
    {plan.observation_count>0&&<p>将清除 {plan.observation_count} 条包含这些导入的净资产历史点，并按剩余持仓重新记录今天的净资产。历史点不能按过去的价格重建。</p>}
    <p className="help">删除的记录需重新导入或从备份恢复。已有手动设置若仍对应保留的资产，会继续保留。</p>
  </div>;
}

export function RemoveImportModal({target,api,onClose,onDone,returnFocus}:{target:RemovalTarget;api:Api;onClose:()=>void;onDone:()=>void|Promise<void>;returnFocus?:HTMLElement|null}) {
  const [plan,setPlan]=useState<Plan|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  useEffect(()=>{let alive=true;setPlan(null);setError('');void api('/imports/removal-preview',target).then(value=>{if(alive)setPlan(value)}).catch(e=>{if(alive)setError((e as Error).message)});return()=>{alive=false}},[api,target.snapshot_id,target.desktop,target.builtin,target.connection_id,target.adapter_id]);
  async function remove(){if(!plan)return;setBusy(true);setError('');try{await api('/imports/remove',{...target,revision:plan.revision});await onDone()}catch(e){setError((e as Error).message);setPlan(null)}finally{setBusy(false)}}
  return <Modal returnFocus={returnFocus} title={target.adapter_id?'清除本平台本地数据':target.snapshot_id?'撤销这次导入':target.desktop?'删除桌面连接及导入数据':'删除连接及导入数据'} onClose={onClose} busy={busy} className="connection-modal">
    <div className="modal-body">{plan?<RemovalSummary plan={plan}/>:!error&&<p role="status"><LoaderCircle size={16} className="spin"/> 正在核对删除范围…</p>}{error&&<div className="notice danger" role="alert">{error}</div>}</div>
    <div className="modal-actions"><button className="secondary" disabled={busy} onClick={onClose}>取消</button><button className="primary import-delete" disabled={!plan||busy} onClick={()=>void remove()}><Trash2 size={16}/>{busy?'正在删除…':target.adapter_id?'确认清除本地数据':'确认删除并回退'}</button></div>
  </Modal>;
}

export function ConnectionDeleteControl({target,api,onDone,disabled=false}:{target:RemovalTarget;api:Api;onDone:()=>void;disabled?:boolean}) {
  const [open,setOpen]=useState(false);
  return <><button className="text-button" disabled={disabled} onClick={()=>setOpen(true)}><Trash2 size={15}/>删除连接及导入数据</button>{open&&<RemoveImportModal target={target} api={api} onClose={()=>setOpen(false)} onDone={()=>{setOpen(false);onDone()}}/>}</>;
}

export function ImportHistory({api,refresh,notify,sourceNames}:{api:Api;refresh:()=>void;notify:(s:string)=>void;sourceNames:Record<string,string>}) {
  const [rows,setRows]=useState<ImportRow[]>([]),[loaded,setLoaded]=useState(false),[error,setError]=useState('');
  const [groups,setGroups]=useState<ConnectionGroup[]>([]);
  const [filter,setFilter]=useState(''),[page,setPage]=useState(0),[target,setTarget]=useState<RemovalTarget|null>(null);
  async function load(){try{const result=await api('/imports');setRows(result.items);setGroups(result.connections||[]);setLoaded(true);setError('')}catch(e){setError((e as Error).message)}}
  useEffect(()=>{void load()},[api]);
  const filtered=rows.filter(row=>!filter||row.account_id===filter),pages=Math.max(1,Math.ceil(filtered.length/20)),currentPage=Math.min(page,pages-1);
  const accounts=Array.from(new Map(rows.map(row=>[row.account_id,row.account])).entries());
  return <section className="panel connection-history import-history">
    <div className="section-head"><div><h2>导入管理</h2><p>撤销误导入的持仓，恢复同一账户 / 分区的上一份记录。包括文件导入与成功同步。</p></div><button className="text-button" onClick={()=>void load()}><RefreshCw size={15}/>刷新</button></div>
    {groups.length>0&&<div className="import-connection-groups"><h3>按连接清理</h3><p className="help">一次清除所选连接、专用凭证及历次导入，其他连接和文件导入保留。已断开或登录失效的来源也可清理。</p>{groups.map(group=><article key={JSON.stringify(group.target)}><div><strong>{group.name}</strong><small>{group.accounts.join('、')||'尚无持仓'} · {group.count} 条导入记录</small></div><button className="secondary" aria-label={'删除 '+group.name+' 连接及导入数据'} onClick={()=>setTarget(group.target)}><Trash2 size={15}/>删除连接及导入数据</button></article>)}</div>}
    <div className="import-history-toolbar"><label>账户<select aria-label="导入账户筛选" value={filter} onChange={e=>{setFilter(e.target.value);setPage(0)}}><option value="">全部账户</option>{accounts.map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label><span>共 {filtered.length} 条导入记录</span></div>
    {error&&<div className="notice danger" role="alert">{error}</div>}
    {!loaded&&!error?<p role="status" className="empty">正在读取导入记录…</p>:filtered.length?<>
      <div className="table-wrap"><table><thead><tr><th>账户与来源</th><th>持仓时间 / 导入时间</th><th>状态</th><th>操作</th></tr></thead><tbody>{filtered.slice(currentPage*20,currentPage*20+20).map(row=><tr key={row.id}>
        <td><strong>{row.account}{partition(row)}</strong><small>{sourceNames[row.source]||row.source} · {method(row)} · {row.holding_count} 项</small></td>
        <td><time>{date(row.as_of)}</time><small>导入于 {date(row.fetched_at)}</small></td><td><span className={'status '+(row.current?'success':'')}>{row.current?'当前采用':'历史记录'}</span></td>
        <td><button className="text-button" aria-label={'撤销 '+row.account+partition(row)+' '+date(row.as_of)+' 的导入'} onClick={()=>setTarget({snapshot_id:row.id})}><Undo2 size={15}/>撤销导入</button></td>
      </tr>)}</tbody></table></div>
      {pages>1&&<div className="import-history-toolbar"><button className="secondary" disabled={currentPage===0} onClick={()=>setPage(currentPage-1)}>上一页</button><span>{currentPage+1} / {pages}</span><button className="secondary" disabled={currentPage===pages-1} onClick={()=>setPage(currentPage+1)}>下一页</button></div>}
    </>:loaded&&<div className="empty"><Database size={25}/><p>尚无导入记录。保存持仓后可在这里管理。</p></div>}
    {target&&<RemoveImportModal target={target} api={api} onClose={()=>setTarget(null)} onDone={()=>{const message=target.snapshot_id?'导入已撤销，持仓已按剩余记录更新':'连接、专用凭证及导入数据已删除';setTarget(null);void load();refresh();notify(message)}}/>}
  </section>;
}

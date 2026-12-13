import {useEffect,useState,useRef} from 'react';
import {ConnectorPreview} from './ConnectorPreview';
import {ConnectorCostSources} from './ConnectorCostSources';

type Api=(path:string,body?:unknown,method?:string)=>Promise<any>;
const issues:Record<string,string>={ambiguous_order:'同一时刻买卖顺序不明',cross_asset_fee:'其他交易扣除此资产手续费',
 unexplained_flow:'存在需要核对成本的转入、转出或兑换',unknown_fee:'费用未知',foreign_fee:'费用币种缺少成本依据',
 unknown_amount:'成交结算金额未知',invalid_trade:'成交数量或金额无效',missing_opening:'缺少期初数量',
 settlement_asset:'结算资产本金需另行核对',quantity_gap:'流水数量与当前持仓不一致',expired_basis:'成本基线已超出流水窗口'};
const blockers:Record<string,string>={authority_changed:'连接授权、凭证或规则已变更，需重新确认基线',source_gap:'缺少对应交易对的完整来源',
 manual_cost:'已有锁定的人工成本，合并成本不会覆盖它',amount_limit:'金额不符合精确分摊范围',time_gap:'余额与流水截止时间尚未完成一致性核对，自动成本暂停'};
const kinds:Record<string,string>={buy:'买入 / 兑入',sell:'卖出 / 兑出',reward:'收益',deposit:'转入',withdraw:'转出',unsupported:'待核对兑换',transfer:'划转'};
const when=(value:number|string)=>new Date(value).toLocaleString('zh-CN',{hour12:false});

export function confirmationBody(action:any,cost:string){
 return {report_id:action.report.id,connection_revision:action.report.connection_revision,expected_basis_revision:action.row.basis_revision,
  asset:action.row.computation.asset,mode:action.mode,cost:action.mode==='manual'?cost:null,confirmed:true};
}

export function PoolCostRows({report,busy,onChoose}:{report:any;busy:boolean;onChoose:(report:any,row:any,mode:string)=>void}){
 return <>{report.rows.map((row:any)=>{const c=row.computation;return <tr key={c.asset}>
  <td>{c.asset}<small>{c.trades} 笔成交 · 收益 {c.rewards}</small></td><td>{c.quantity}</td><td>{c.quantity_complete?c.accounted_quantity:'未知（仅有部分已解释数量）'}</td>
  <td>{row.applied_cost??c.candidate_cost??'未知'}</td><td>{row.applied_cost!=null?'已确认基线':c.candidate_cost!=null?'待确认范围':'存在缺口'}{c.issues.map((issue:any,i:number)=><small key={i}>{issues[issue.code]||'需要重新核对'}</small>)}{row.blockers.map((code:string)=><small key={code}>{blockers[code]}</small>)}<small>{row.used_counter?'收益使用同产品累计计数器核对':'收益使用已入账活动'}</small></td>
  <td>{report.retired ? '只读' : <>{c.candidate_cost!=null&&row.applied_cost==null&&<button className="text-button" disabled={busy||report.stale||c.quantity==='0'} onClick={()=>onChoose(report,row,'history')}>核对并应用</button>}<button className="text-button" disabled={busy||report.stale||c.quantity==='0'||row.blockers.includes('manual_cost')} onClick={()=>onChoose(report,row,'manual')}>补录合并成本</button></>}</td>
 </tr>})}</>;
}

export function PoolFlowRows({events,page=0}:{events:any[];page?:number}){
 return <>{events.slice(page*100,(page+1)*100).map((event:any)=><tr key={event.id}><td>{when(event.time)}</td><td>{kinds[event.kind]}</td><td>{event.asset} · {event.quantity}</td><td>{event.amount??'未知'}</td><td>{event.fees===null?'未知':event.fees.length?event.fees.map((fee:any)=>fee.quantity+' '+fee.asset).join('、'):'已确认无费用'}</td></tr>)}</>;
}

export function ConnectorCosts({api,revision,onChange,onSourceAvailability}:{api:Api;revision:string;onChange:()=>void;onSourceAvailability?:(available:boolean)=>void}){
 const [reports,setReports]=useState<any[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [action,setAction]=useState<any>(null),[checked,setChecked]=useState(false),[cost,setCost]=useState('');
 const [preview,setPreview]=useState<any>(null),[pages,setPages]=useState<Record<string,number>>({});
 const [reading,setReading]=useState<string|null>(null),activeRead=useRef<string|null>(null);
 useEffect(()=>()=>{if(activeRead.current)void api('/connectors/connections/'+activeRead.current+'/cancel',{}).catch(()=>{})},[]);
 useEffect(()=>{let live=true;api('/connectors/costs').then(value=>{if(live)setReports(value)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[api,revision]);
 async function work(fn:()=>Promise<void>){setBusy(true);setError('');try{await fn()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function reload(){setReports(await api('/connectors/costs'));onChange()}
 async function read(report:any){
  setAction(null);setReading(report.connection_id);activeRead.current=report.connection_id;
  try{setPreview({report,value:await api('/connectors/connections/'+report.connection_id+'/preview',{})})}
  catch(error){activeRead.current=null;throw error}finally{setReading(null)}
 }
 function choose(report:any,row:any,mode:string){setAction({report,row,mode});setChecked(false);setCost('');setError('')}
 async function confirm(){
  await api('/connectors/connections/'+action.report.connection_id+'/costs/confirm',confirmationBody(action,cost));
  setAction(null);setChecked(false);await reload();
 }
 return <section aria-label="连接器合并成本">
  <ConnectorCostSources api={api} revision={revision} onChange={onChange} onAvailability={onSourceAvailability}/>
  {reports.map(report=>{const page=pages[report.id]||0;return <section key={report.connection_id}>
   <div className="cost-report-head"><h3>{report.provider} · {report.account} · {report.label}</h3>{!report.retired && <button className="secondary" disabled={busy||!report.connection_revision||report.can_refresh===false} onClick={()=>void work(()=>read(report))}>重新读取并预览</button>}</div>
   <p className="help">{when(report.window.start)} 至 {when(report.window.end)} · {report.events.length} 条活动。成本币种：{report.quote_asset}。合并池按数量精确分摊；收益不增加现金支出，这不是税务成本。</p>
   {!report.retired && <><p className="help">来源仅覆盖已声明业务；首次流水候选需要核对零期初、范围及其他交易对、P2P、合约、空投等未覆盖变化。人工录入的金额必须是当前合并池的实际剩余总成本。</p>
   <p className="help">流水截止点取自本次余额观察。两次观察之间发生买卖、划转或其他无法核对的变化时，本次读取停止；待账户活动稳定后重试。</p></>}
   {report.retired && <p className="notice">此方式已停用。可在此查看当时的流水与成本记录。</p>}
   {!report.retired&&report.stale&&<p className="notice warning">报告对应的持仓或授权已变化，旧报告仅供查看。请重新读取并确认完整持仓。</p>}
   <div className="table-wrap"><table><thead><tr><th>资产</th><th>合并数量</th><th>流水解释数量</th><th>剩余成本 · {report.quote_asset}</th><th>核对状态</th><th>操作</th></tr></thead><tbody><PoolCostRows report={report} busy={busy} onChoose={choose}/></tbody></table></div>
   <details className="cost-flows"><summary>查看规范化流水（{report.events.length} 条）</summary><div className="table-wrap"><table><thead><tr><th>时间</th><th>业务</th><th>资产 / 数量</th><th>结算金额 · {report.quote_asset}</th><th>费用</th></tr></thead><tbody><PoolFlowRows events={report.events} page={page}/></tbody></table></div>
    {report.events.length>100&&<p><button className="secondary" disabled={page===0} onClick={()=>setPages({...pages,[report.id]:page-1})}>上一页</button> 第 {page+1} 页 <button className="secondary" disabled={(page+1)*100>=report.events.length} onClick={()=>setPages({...pages,[report.id]:page+1})}>下一页</button></p>}
   </details>
  </section>})}
  {reading&&<p role="status">正在读取并核对完整流水… <button className="secondary" onClick={()=>void api('/connectors/connections/'+reading+'/cancel',{}).catch(error=>setError(error.message))}>取消读取</button></p>}
  {action&&<section className="cost-confirm" aria-label="确认合并成本">
   <h3>{action.row.computation.asset} · {action.mode==='manual'?'补录剩余总成本':'应用已核对流水成本'}</h3>
   {action.mode==='manual'?<label className="field">当前合并池剩余总成本（{action.report.quote_asset}）<input type="text" inputMode="decimal" value={cost} onChange={event=>setCost(event.target.value)} placeholder="填写实际成本，不是当前市值"/></label>:<p>确认金额：{action.row.computation.candidate_cost} {action.report.quote_asset}</p>}
   <label className="cost-check"><input type="checkbox" checked={checked} onChange={event=>setChecked(event.target.checked)}/><span>{action.mode==='manual'?'我已核对这是所有关联钱包合计的当前剩余成本，包含买入费用。':'我已核对查询期初为零持仓，期间只有报告中已声明的业务，没有其他交易对、转入或未覆盖的成本变化。'}</span></label>
   <button className="secondary" disabled={busy} onClick={()=>setAction(null)}>取消</button><button className="primary" disabled={busy||!checked||action.mode==='manual'&&!/^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(cost)} onClick={()=>void work(confirm)}>确认保存成本</button>
  </section>}
  {preview&&<section className="cost-confirm" aria-label="更新合并成本的持仓预览"><h3>先核对完整持仓</h3><ConnectorPreview preview={preview.value} manifest={{scopes:{}}}/>
   <button className="secondary" disabled={busy} onClick={()=>void work(async()=>{await api('/connectors/connections/'+preview.report.connection_id+'/cancel',{});activeRead.current=null;setPreview(null)})}>取消</button>
   <button className="primary" disabled={busy} onClick={()=>void work(async()=>{await api('/connectors/commit',{preview_id:preview.value.preview_id});activeRead.current=null;setPreview(null);await reload()})}>确认完整持仓并保存</button>
  </section>}
  {error&&<p className="notice danger" role="alert">{error}</p>}
 </section>;
}

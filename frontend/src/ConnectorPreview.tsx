import {instrumentLabel} from './InstrumentPermissions';
import {ActivityPreview} from './ActivityPreview';

export function ConnectorPreview({preview,manifest}:{preview:any;manifest:any}){
 return <>
  <p>本地账户：{preview.account_name}。请核对完整持仓；空范围确认后会清除该范围的当前持仓。</p>
  {preview.snapshots.some((s:any)=>s.historical)&&<p className="notice">较早的结单会保存到历史并参与成本核对，不会覆盖日期更新的当前持仓。</p>}
  {preview.identity_kind==='weak'&&<p className="notice warning">{preview.identity_hint&&<>来源显示名：<strong>{preview.identity_hint}</strong>。请核对对应的本地账户。<br/></>}来源只有弱身份依据，每次均需手动核对，不能开启自动同步。</p>}
  {preview.snapshots.map((snapshot:any)=>{
   const previous=preview.previous?.find((p:any)=>p.partition_id===snapshot.partition_id);
   const removed=previous?.holdings?.filter((h:any)=>!snapshot.holdings.some((n:any)=>n.market===h.market&&n.symbol===h.symbol&&n.currency===h.currency))||[];
   const content=<>
    <h4>{manifest.scopes[snapshot.summary.connector_scope||snapshot.partition_id]?.label||snapshot.partition_id} · {new Date(snapshot.as_of).toLocaleString()}</h4>
    <p>来源市值合计：{Object.entries(snapshot.summary.totals).map(([currency,value])=>`${currency} ${value}`).join(' · ')||'未知'}</p>
    <p>来源负债：{Object.entries(snapshot.liabilities||{}).map(([currency,value])=>`${currency} ${value}`).join(' · ')||'未报告'}</p>
    {snapshot.summary.valuation==='source'&&<p className="help">保留来源金额与盈亏口径，独立行情不会重估此快照。</p>}
    {snapshot.summary.reported_totals&&<p className="notice"><span><strong>来源页头收益（{snapshot.summary.reported_totals.currency}）</strong><br/>
     {snapshot.summary.reported_totals.daily_label}：{snapshot.summary.reported_totals.daily??'未知'} · {snapshot.summary.reported_totals.cumulative_label}：{snapshot.summary.reported_totals.cumulative??'未知'}<br/>
     来源收益不用于反推份额、净值或成本。</span></p>}
    {snapshot.summary.statement_activity&&<p className={snapshot.summary.statement_activity.complete?'notice':'notice warning'}>{snapshot.summary.statement_activity.complete?'成交与费用已核对。':'自动成本待核对。'}{snapshot.summary.statement_activity.reason}</p>}
    {snapshot.summary.pooled_activity&&<ActivityPreview activity={snapshot.summary.pooled_activity}/>}
    {snapshot.summary.position_reconstruction&&<p className="notice"><span>持仓由你确认的 {new Date(snapshot.summary.position_reconstruction.baseline_as_of).toLocaleString()} 基线与其后成交重建，截止 {new Date(snapshot.summary.position_reconstruction.through).toLocaleString()}。<br/>发生后续成交的资产成本未知；其余已知成本来自你确认的基线。请核对拆股及非成交转入转出等变化。</span></p>}
    {snapshot.summary.position_quotes&&<p className="help">报价为读取时的买卖中价，市值按已核验数量计算；无法取得有效报价的资产保留数量，价格和市值显示未知。</p>}
    {snapshot.warnings?.map((warning:string,i:number)=><p className="notice warning" key={i}>{warning}</p>)}
    {!snapshot.historical&&removed.length>0&&<p className="notice warning">此前存在、此次未出现的资产将从当前持仓移除：{removed.map((h:any)=>h.name+' ('+h.symbol+')').join('、')}。历史仍保留。</p>}
    <div className="table-wrap"><table><thead><tr><th>资产</th><th>币种</th><th>数量</th><th>来源单价</th><th>来源市值</th><th>{snapshot.summary.position_reconstruction?'剩余成本（基线）':'来源成本'}</th></tr></thead>
     <tbody>{snapshot.holdings.map((h:any,i:number)=>{const source=snapshot.summary.instrument_mapping?.sources?.[`${h.market}:${h.symbol}`];return <tr key={i}><td>{h.name} · {h.symbol}{source&&<><small>{instrumentLabel(h)}</small>{source.symbol!==h.symbol&&<small>来源代码：{source.symbol} · 原始数量：{source.quantity}</small>}{!source.mapped&&<small>未匹配标的映射，保留来源代码待核对。</small>}</>}</td><td>{h.currency}</td><td>{h.quantity??'未知'}</td><td>{h.price??'未知'}{snapshot.summary.position_quotes&&h.price_as_of&&<small>读取于 {new Date(h.price_as_of).toLocaleString()}</small>}</td><td>{h.value??'未知'}</td><td>{h.cost??'未知'}</td></tr>})}</tbody>
    </table></div>
    {Object.keys(snapshot.summary.reported_returns||{}).length>0&&<div className="table-wrap"><table><thead><tr><th>资产</th><th>当日盈亏</th><th>累计盈亏</th><th>来源收益率</th></tr></thead><tbody>{snapshot.holdings.filter((h:any)=>snapshot.summary.reported_returns[`${h.market||''}:${h.symbol}`]).map((h:any)=>{const r=snapshot.summary.reported_returns[`${h.market||''}:${h.symbol}`];return <tr key={`${h.market}:${h.symbol}`}><td>{h.name} · {h.currency}</td><td>{r.daily??'未知'}<small>{r.daily_label}</small></td><td>{r.cumulative??'未知'}<small>{r.cumulative_label}</small></td><td>{r.percent==null?'未知':`${r.percent}%`}</td></tr>})}</tbody></table></div>}
    {!snapshot.holdings.length&&<p className="notice warning">该范围完整读取结果为空。</p>}
   </>;
   const key=snapshot.partition_id+':'+snapshot.as_of;
   return snapshot.historical?<details key={key}><summary>历史结单 · {new Date(snapshot.as_of).toLocaleDateString()}</summary>{content}</details>:<section key={key}>{content}</section>;
  })}
 </>;
}

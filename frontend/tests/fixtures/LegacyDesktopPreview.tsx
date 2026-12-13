// Historical preview rendering fixture; never imported by the shipped UI.
const money=(n:any,digits=2)=>n==null?'未知':Number(n).toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});

export function DesktopPreview({preview,account}:{preview:any;account:string}){
 const snap=preview.snapshot,cash=snap.summary.cash,stocks=snap.holdings.filter((h:any)=>h.category!=='cash'),cashOnly=snap.summary.coverage==='usd_cash';
 return <>
  <div className="preview-heading"><span className="status success">预览 · 尚未保存</span><h3>{account}</h3><p>{preview.identity_hint} · {cashOnly?`美元现金 ${money(cash.total)} USD`:<>{stocks.length} 项美股 · 市值 {money(snap.summary.stock_total??snap.summary.total)} USD{cash&&` · 美元现金 ${money(cash.total)} USD`}</>}</p><p>桌面读取时间：{new Date(snap.as_of).toLocaleString('zh-CN',{hour12:false})}</p></div>
  {!cashOnly&&<div className="table-wrap preview-table"><table><thead><tr><th>股票</th><th className="num">数量</th><th className="num">购买均价（USD）</th><th className="num">市值（USD）</th><th className="num">持仓盈亏（USD）</th></tr></thead><tbody>{stocks.map((h:any)=>{const r=snap.summary.reported_returns[h.symbol];return <tr key={h.symbol}><td><strong>{h.name}</strong><small>{h.symbol}</small></td><td className="num">{h.quantity}</td><td className="num">{money(r.unit_cost,3)}</td><td className="num">{money(h.value)}</td><td className="num"><strong>{money(r.cumulative)}</strong><small>{money(r.percent)}%</small></td></tr>})}</tbody></table></div>}
  {cash&&<section aria-label="美元现金核对"><h3>美元现金</h3><p className="help">来源：{cash.source}。可用现金与冻结资金合计入账，可取现金不重复相加，购买力不计入现金。</p><div className="table-wrap"><table><thead><tr><th>可用现金</th><th>冻结资金</th><th>现金合计（USD）</th></tr></thead><tbody><tr><td>{money(cash.available)}</td><td>{money(cash.frozen)}</td><td><strong>{money(cash.total)}</strong></td></tr></tbody></table></div><p className="help">保存后替换同账户结单中的美元现金；即使现金为零，也会更新旧余额。</p></section>}
  <div className="notice"><span>{cashOnly?'本次仅更新美元现金，美股持仓不变；美股由独立任务或结单更新，其他币种现金与负债沿用结单。未导入的资产仍未知，本次金额不代表账户总资产。':cash?(preview.has_statement?'其他币种现金与负债继续使用最近结单的金额及日期；结单邮箱可继续运行。':'此账户尚无完整结单：其他币种现金与负债未知，本次仅包含美股与美元现金，不代表账户总资产。'):'本次仅更新美股；美元现金由独立现金任务或最近结单提供，其他现金与负债沿用结单。未导入的资产仍未知，本次合计不代表账户总资产。'}</span></div>
  {!cashOnly&&<p className="help">同时核对普通美股和碎股后更新美股列表，已卖出的股票退出当前持仓。购买均价按客户端显示精度记录；手动盈亏和成本优先，同步不会覆盖。</p>}
 </>;
}


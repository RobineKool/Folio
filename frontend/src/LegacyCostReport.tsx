import './costs.css';
import {money, when} from './costFormat';

const kinds:Record<string,string>={buy:'买入 / 兑入',sell:'卖出 / 兑出',reward:'理财收益',deposit:'充值 / 转入',withdraw:'提现 / 转出',unsupported:'待核对兑换'};

export function LegacyCostReport({report}:{report:any}){
 return <section aria-label="旧版成本记录">
  <div className="cost-report-head"><h3>旧版流水记录（只读）</h3><span>{report.flow_count} 条 · {when(report.at)}</span></div>
  <p className="notice">此报告记录当时的流水和已保存成本。下表中未应用的候选金额仅供追溯。</p>
  <p className="help">历史查询 {when(report.start)} 至 {when(report.through)}。现货交易对：{report.pairs.join('、')||'暂无可查询 USDT 对'}；另查闪兑、充值、提现与 理财收益，未覆盖全部业务。</p>
  <div className="table-wrap"><table><thead><tr><th>标的</th><th className="num">当时三钱包数量</th><th className="num">流水推算数量</th><th className="num">历史剩余成本 · USDT</th><th>历史核对结果</th></tr></thead><tbody>{report.rows.map((r:any)=><tr key={r.asset}><td><strong>{r.asset}</strong><small>{r.trades} 笔成交 · 收益 {money(r.rewards,8)}</small></td><td className="num">{money(r.quantity,8)}</td><td className="num">{money(r.reconstructed_quantity,8)}</td><td className="num">{money(r.applied?r.applied_cost:r.candidate_cost)}</td><td className="cost-reason"><span className="status">{r.applied?'历史已确认基线':r.candidate_cost!==null?'历史候选（未应用）':'历史存在缺口'}</span><small>{r.reason}</small>{r.reward_evidence&&<small>收益依据：{r.reward_evidence}</small>}</td></tr>)}</tbody></table></div>
  <details className="cost-flows"><summary>查看已读取流水（{report.flow_count} 条）</summary><div className="table-wrap"><table><thead><tr><th>时间</th><th>业务</th><th>标的 / 数量</th><th>成交金额 · USDT</th><th>手续费</th></tr></thead><tbody>{report.flows.map((f:any)=><tr key={f.id}><td>{when(f.time)}</td><td>{kinds[f.kind]}{f.note&&<small>{f.note}</small>}</td><td>{f.asset} · {money(f.quantity,8)}</td><td>{f.kind==='buy'||f.kind==='sell'?money(f.amount,8):'—'}</td><td>{Number(f.fee)>0?`${money(f.fee,8)} ${f.fee_asset}`:'—'}</td></tr>)}</tbody></table></div></details>
 </section>;
}

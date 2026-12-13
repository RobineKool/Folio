import {Icon} from '../../ui/Icon';
import type {Row} from '../../types';

const when = (s: string) => new Date(s).toLocaleString('zh-CN', {hour12: false});

/** Receipt records already counted through their matching asset (same rules as the classic panel). */
export function Receipts({rows}: {rows: Row[]}) {
  const receipts = rows.filter((h) => h.excluded && ['earn_receipt', 'representation_receipt'].includes(h.exclusion_reason || '') && h.receipt_match);
  if (!receipts.length) return null;
  return <details className="ledger">
    <summary><Icon name="file" size={17}/><span>凭证记账对账 <b>{receipts.length}</b></span><small>已由对应资产统计 · 不重复计入</small><Icon name="down" size={15} className="ledger-chev"/></summary>
    <p className="ledger-note">以下凭证已匹配同账户的对应资产，只保留原始记录供核对，不计入资产、持仓数量、待估值或盈亏。凭证份额与对应余额可能是不同单位，不能直接相加，也不能把差额当作收益。</p>
    <div className="ledger-wrap"><table aria-label="凭证记账对账明细"><thead><tr><th>记账代码 / 账户</th><th className="num">凭证原始份额</th><th>对应标的 / 来源</th><th className="num">对应余额（原单位）</th><th>持仓截至时间</th><th>处理</th></tr></thead>
      <tbody>{receipts.map((h) => <tr key={h.id}>
        <td><strong>{h.symbol}</strong><small>{h.account}</small></td>
        <td className="num">{h.quantity}</td>
        <td><strong>{h.receipt_match!.symbol}</strong><small>{h.receipt_match!.provider || '币安'} · {h.receipt_match!.label || 'Simple Earn 活期'}</small></td>
        <td className="num">{h.receipt_match!.flexible_quantity} {h.receipt_match!.symbol}</td>
        <td><span>{h.receipt_match!.source_label || '现货'}：{when(h.as_of)}</span><small>对应资产：{when(h.receipt_match!.as_of)}</small><small>允许相差 {((h.receipt_match!.max_age_seconds ?? 86400) / 3600).toLocaleString('zh-CN')} 小时</small></td>
        <td><span className="ledger-ok">已排除重复统计</span></td>
      </tr>)}</tbody></table></div>
    <p className="ledger-note">匹配限定于已核实的代码、同一账户及连接，并按已授权规则核对来源和时间。缺少对应持仓或同步信息时，记录会回到持仓明细里提示核对。</p>
  </details>;
}

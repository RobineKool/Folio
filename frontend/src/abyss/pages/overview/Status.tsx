import {partitionCount, partitionRows} from '../../../partitionProjection';
import type {CSSProperties} from 'react';
import {CountUp} from '../../motion';
import {fmt, num, pct, signedPct} from '../../format';
import {Crystal} from '../../ui/Crystal';
import {Icon} from '../../ui/Icon';
import {platform} from '../../model';
import type {Dashboard} from '../../types';

/** Big numbers shrink so long totals (CNY, millions) stay inside their slab. */
const fit = (text: string, max: number, width: number) => Math.min(max, Math.floor(width / (Math.max(1, text.length) * 0.56)));

export function Status({state, base, onImport, onCash}: {state: Dashboard; base: string; onImport: () => void; onCash: () => void}) {
  const rows = partitionRows(state.holdings.filter((h) => !h.hidden_by_default));
  const counted = rows.filter((h) => !h.excluded && !h.symbol.startsWith('ROUNDING'));
  const valued = counted.filter((h) => h.base_value !== null).length;
  const net = num(state.net), pnl = num(state.pnl.unrealized);
  const platforms = new Set(state.sources.map((s) => platform(s.source))).size;
  const pnlTone = pnl === null || pnl === 0 ? 'flat' : pnl > 0 ? '' : 'loss';
  return <section className="overview-status" aria-label="资产状态">
    <div className="slab slab-net" style={{'--f': 0} as CSSProperties}><i className="flash"/>
      <span className="s-code">01 / NET ASSETS</span><span className="s-label">{state.missing_valuations ? '已估值净资产' : '净资产'}</span>
      <div className="s-value" style={{'--value-size': fit(fmt(net), 98, 520) + 'px', '--value-length': fmt(net).length} as CSSProperties}><strong><CountUp value={net} delay={560} duration={1000}/></strong><small>{base}</small></div>
      <div className="s-foot">资产 {fmt(state.gross)} − 负债 {fmt(state.liabilities)} · 已估值 {valued} / {counted.length} 项</div>
      <div className="s-actions">
        <button className="btn btn-ink" onClick={onImport}><Icon name="plus"/>导入持仓</button>
        <button className="btn btn-line btn-sm" onClick={onCash}><Icon name="wallet"/>场外现金</button>
      </div>
    </div>
    <div className="slab slab-pnl" style={{'--f': 1} as CSSProperties}><i className="flash"/>
      <span className="s-code">02 / UNREALIZED P&amp;L</span><span className="s-label">持仓盈亏</span>
      <div className={'s-value ' + pnlTone} style={{'--value-size': fit((pnl ?? 0) > 0 ? '+' + fmt(pnl) : fmt(pnl), 58, 330) + 'px', '--value-length': fmt(pnl).length + 1} as CSSProperties}><strong><CountUp value={pnl} sign delay={660} duration={1000}/></strong><small>{base}</small></div>
      <div className="s-foot">{state.pnl.rate_estimated ? '参考收益率' : '收益率'} {signedPct(state.pnl.percent)} · 盈亏覆盖 {pct(state.pnl.coverage)}</div>
    </div>
    <div className="slab slab-count" style={{'--f': 2} as CSSProperties}><i className="flash"/>
      <span className="s-code">03 / HOLDINGS</span>
      <div className="s-value"><strong><CountUp value={counted.length} digits={0} delay={720} duration={700}/></strong><small>项持仓</small></div>
      <div className="s-foot">{platforms} 个平台 · {partitionCount(state.sources, state.holdings)} 个账户分区</div>
    </div>
    <Crystal/>
  </section>;
}

import {useMemo, useState, type KeyboardEvent} from 'react';
import {fmt, signed} from '../../format';
import type {Dashboard} from '../../types';
import {EmptyPanel} from '../../ui/PageParts';

const W = 860, H = 280, L = 86, R = 28, T = 22, B = 38;

export function HistoryChart({history, base}: {history: Dashboard['history']; base: string}) {
  const [picked, setPicked] = useState<number | null>(null);
  const data = useMemo(() => {
    const rows = history.filter((p) => p.net !== null && Number.isFinite(Number(p.net)));
    if (rows.length < 2) return null;
    const values = rows.map((p) => Number(p.net)), min = Math.min(...values), max = Math.max(...values);
    const margin = Math.max((max - min) * .12, Math.abs(max) * .015, 1);
    const lo = min - margin, hi = max + margin;
    const x = (i: number) => L + i / (rows.length - 1) * (W - L - R);
    const y = (v: number) => T + (hi - v) / (hi - lo) * (H - T - B);
    const points = rows.map((p, i) => ({...p, value: values[i], x: x(i), y: y(values[i])}));
    const line = points.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(2)} ${p.y.toFixed(2)}`).join(' ');
    return {points, line, ticks: Array.from({length: 5}, (_, i) => ({value: lo + i * (hi - lo) / 4, y: y(lo + i * (hi - lo) / 4)}))};
  }, [history]);
  if (!data) return <EmptyPanel>净资产记录会随导入与同步逐日积累。至少两个记录日后显示趋势。</EmptyPanel>;
  const {points, line, ticks} = data;
  const index = Math.min(picked ?? points.length - 1, points.length - 1), selected = points[index];
  function key(event: KeyboardEvent<SVGSVGElement>) {
    const next = event.key === 'ArrowLeft' ? index - 1 : event.key === 'ArrowRight' ? index + 1 : event.key === 'Home' ? 0 : event.key === 'End' ? points.length - 1 : null;
    if (next === null) return;
    event.preventDefault(); setPicked(Math.max(0, Math.min(points.length - 1, next)));
  }
  return <div className="pnl chart-pnl is-in">
    <div className="chart-box">
      <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label={`净资产记录曲线，${base}；左右方向键选择记录，Home 和 End 跳到首尾`} tabIndex={0} onKeyDown={key}
        onPointerMove={(e) => { const rect = e.currentTarget.getBoundingClientRect(); const x = (e.clientX - rect.left) / rect.width * W; setPicked(Math.max(0, Math.min(points.length - 1, Math.round((x - L) / (W - L - R) * (points.length - 1))))); }}
        onPointerLeave={() => setPicked(null)}>
        <defs><linearGradient id="abyss-history-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#27e3f2" stopOpacity=".32"/><stop offset="1" stopColor="#27e3f2" stopOpacity="0"/></linearGradient></defs>
        {ticks.map((t, i) => <g className="ch-grid" key={i}><line x1={L} x2={W - R} y1={t.y} y2={t.y}/><text x={L - 12} y={t.y + 4}>{fmt(t.value, Math.abs(t.value) < 100 ? 2 : 0)}</text></g>)}
        {points.map((p, i) => (i % Math.max(1, Math.ceil((points.length - 1) / 6)) === 0 || i === points.length - 1) && <text key={p.date} className="ch-x" x={p.x} y={H - 12}>{p.date.slice(5)}</text>)}
        <path className="ch-area" d={`${line} L${points[points.length - 1].x} ${H - B} L${L} ${H - B} Z`} fill="url(#abyss-history-fill)"/>
        <path className="ch-line" d={line} pathLength={1000}/>
        <line className="ch-cursor" x1={selected.x} x2={selected.x} y1={T} y2={H - B}/>
        {points.map((p, i) => <rect key={p.date} className={'ch-pt' + (i === index ? ' is-on' : '')} x={p.x - 4} y={p.y - 4} width={8} height={8} transform={`rotate(45 ${p.x} ${p.y})`}/>)}
      </svg>
      <div className={'chart-tip' + (selected.x > W * .7 ? ' is-left' : '')} style={{left: `${selected.x / W * 100}%`, top: `${selected.y / H * 100}%`}} aria-live="polite"><b>{fmt(selected.net)} {base}</b><small>{selected.date}{index > 0 && ` · ${signed(selected.value - points[index - 1].value)}`}</small></div>
    </div>
    <p className="pnl-foot">按本机记录日展示。记录可能沿用较旧的持仓，不能当作实时市值；净资产变化也不等于投资收益。</p>
    <details className="history-table"><summary>查看净资产记录明细</summary><div className="data-table"><table><thead><tr><th>记录日</th><th>净资产 · {base}</th></tr></thead><tbody>{points.map((p) => <tr key={p.date}><td>{p.date}</td><td>{fmt(p.net)}</td></tr>)}</tbody></table></div></details>
  </div>;
}

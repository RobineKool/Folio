// View-model helpers: the same data rules as the classic interface (portfolioGrouping, ProfitDisplay,
// HoldingsSection), shaped for the new screens.
import {allocationGroups, categories, groupBucket, holdingLocation, holdingTotal, platform, risks, selectAllocation, valued, type GroupMode, type HoldingBranch} from '../portfolioGrouping';
import {priceKinds} from '../PortfolioTools';
import {platformProfitLabel} from '../profitSummary';
import {csvCell} from '../csv';
import {ageDays, day, stamp} from './format';
import type {Dashboard, Row, SyncEvent, TagCatalog} from './types';

export {categories, risks, platform, groupBucket, selectAllocation, holdingLocation, holdingTotal, valued};
export type {GroupMode, HoldingBranch};

/** Source keys to display names; custom platforms are added from the dashboard. */
export const SOURCE_NAMES: Record<string, string> = {usmart: '盈立 SG', licaitong: '微信理财通', binance_costs: '币安 · 成本核对', binance_spot: '币安 · 现货', binance_earn: '币安 · Earn', binance_funding: '币安 · 资金钱包', binance_stocks: '币安 · 真实美股', manual: '其他平台', cash: '场外现金', usmart_desktop: '盈立 SG · 美股账户同步', usmart_desktop_cash: '盈立 SG · 现金账户同步', usmart_mail: '盈立 · 邮箱', licaitong_mail: '理财通 · 资产证明邮箱', licaitong_web: '理财通 · 网页市值', fx: 'ECB 汇率'};

export const RISK: Record<string, {en: string; label: string; color: string}> = {
  low: {en: 'LOW', label: '低风险', color: '#6de2c8'},
  medium: {en: 'MID', label: '中风险', color: '#ffd48a'},
  high: {en: 'HIGH', label: '高风险', color: '#ff94b6'},
  unclassified: {en: 'N/A', label: '待分类', color: '#b8c8e5'},
};
const riskByLabel = Object.fromEntries(Object.entries(RISK).map(([k, v]) => [v.label, k]));
const CATEGORY_EN: Record<string, string> = {cash: 'CASH', stock: 'STOCKS', etf: 'ETF', money_fund: 'MONEY', bond_fund: 'BONDS', mixed_fund: 'MIXED', equity_fund: 'EQUITY', commodity_fund: 'COMMODITY', crypto: 'CRYPTO', stablecoin: 'STABLE', other: 'OTHER'};
const categoryByLabel = Object.fromEntries(Object.entries(categories).map(([k, v]) => [v, k]));
const PALETTE = ['#22dcf1', '#418bff', '#f7faff', '#bba7ff', '#fd81b5', '#8bdebe', '#f8d580', '#7093cb'];

export type Dim = {mode: GroupMode; label: string};
export function dimensions(catalog: TagCatalog): Dim[] {
  return [
    {mode: 'category', label: '资产类型'}, {mode: 'platform', label: '平台'}, {mode: 'risk', label: '风险'},
    {mode: 'currency', label: '计价币种'}, {mode: 'exposure', label: '主要敞口'}, {mode: 'liquidity', label: '资金配置'},
    ...catalog.groups.map((g) => ({mode: `custom:${g.id}` as GroupMode, label: g.name})),
  ];
}

export type Bucket = HoldingBranch & {color: string; en?: string};
/** Groups for the ring and the tabs, largest first. Risk keeps its own colours. */
export function buckets(rows: Row[], mode: GroupMode): Bucket[] {
  return allocationGroups(rows, mode).map((g, i) => ({
    ...g,
    color: mode === 'risk' ? RISK[riskByLabel[g.label] || 'unclassified'].color : PALETTE[i % PALETTE.length],
    en: mode === 'category' ? CATEGORY_EN[categoryByLabel[g.label]] : mode === 'risk' ? RISK[riskByLabel[g.label]]?.en : undefined,
  }));
}

export const isCash = (h: Row) => h.category === 'cash';
export const isRounding = (h: Row) => h.symbol.startsWith('ROUNDING');
export const canProfit = (h: Row) => !isCash(h) && !isRounding(h) && !h.excluded;

export type Profit = {kind: 'value'; amount: string | null; currency: string; rate: string | null; rateLabel: string; basis: string; review: boolean} | {kind: 'cash' | 'rounding' | 'excluded'; label: string};
/** One profit per holding, as in the classic cards: manual first, then source, then value minus cost. */
export function profitOf(h: Row, base: string): Profit {
  if (h.excluded) return {kind: 'excluded', label: '重复记录 · 未计入合计'};
  if (isCash(h)) return {kind: 'cash', label: '现金余额'};
  if (isRounding(h)) return {kind: 'rounding', label: '账户舍入调整'};
  const inBase = h.unrealized != null;
  const amount = inBase ? h.unrealized : h.pnl_amount ?? null;
  const currency = inBase ? base : h.pnl_currency || h.currency;
  const source = h.pnl_source || (h.cost == null ? 'unknown' : 'cost');
  const basis = source.startsWith('manual') ? '手动 · 同步保留' : source === 'platform' ? platformProfitLabel(h) : source === 'unknown' ? '待补充成本或盈亏' : amount == null ? '待补行情 / 汇率' : '按成本计算';
  return {kind: 'value', amount, currency, rate: h.unrealized_percent, rateLabel: h.pnl_rate_estimated ? '参考收益率' : '收益率', basis: basis + (h.valuation_kind === 'estimate' ? ' · 估算' : ''), review: !!h.pnl_needs_review};
}

export function valuationLabel(h: Row) {
  if (h.excluded) return '未计入合计';
  const when = !h.price_as_of ? '' : h.valuation_kind === 'nav' ? day(h.price_as_of) : stamp(h.price_as_of);
  return (priceKinds[h.valuation_kind] || '参考估值') + (when ? ' · ' + when : '') + (h.price_stale ? ' · 较旧' : '');
}
export const asOfParts = (h: Row): [string, string] => [h.method === 'web' ? '网页读取于' : h.method === 'desktop' ? '桌面读取于' : '持仓截至', day(h.as_of)];
export const asOfLabel = (h: Row) => asOfParts(h).join(' ');
export const isStale = (h: Row) => ageDays(h.as_of) > 3;
export const costAction = (h: Row) => (isCash(h) ? '修改余额' : h.pnl_needs_review ? '核对成本' : h.cost == null ? '补充成本' : '修改成本');

/** The ring follows every filter except the small-amount switch, like the classic chart. */
export function sortedRows(rows: Row[]) {
  return [...rows].sort((a, b) => Number(!!a.excluded) - Number(!!b.excluded) || Number(b.base_value || 0) - Number(a.base_value || 0) || a.name.localeCompare(b.name, 'zh-CN'));
}

// ---------- attention ----------
export type Attention = {key: string; kind: 'error' | 'stale' | 'review' | 'value'; title: string; text: string; action: string; target: {page: 'sync'; source?: string; records?: boolean} | {holding: string}};

/** Latest event per source; a source whose newest event failed still needs attention. */
function failures(events: SyncEvent[], names: Record<string, string>) {
  const latest = new Map<string, SyncEvent>();
  for (const e of events) {
    const prev = latest.get(e.source);
    if (!prev || new Date(e.at) > new Date(prev.at)) latest.set(e.source, e);
  }
  return [...latest.values()].filter((e) => e.status === 'error').map((e) => ({e, name: e.name || names[e.source] || e.source}));
}

export function attention(state: Dashboard, names: Record<string, string>): Attention[] {
  const out: Attention[] = [];
  for (const {e, name} of failures(state.events, names)) {
    out.push({key: 'error:' + e.source, kind: 'error', title: name, text: '上次同步失败：' + (e.message || '请查看同步记录'), action: '查看记录', target: {page: 'sync', source: e.source, records: true}});
  }
  for (const job of state.jobs) {
    if (job.state?.status === 'error' && !job.running && !out.some((a) => a.key === 'error:' + job.id)) {
      out.push({key: 'error:' + job.id, kind: 'error', title: job.name, text: '需检查：' + (job.state.message || '上次同步没有完成'), action: '去处理', target: {page: 'sync', source: job.id}});
    }
  }
  for (const s of state.sources.filter((x) => ageDays(x.as_of) > 3).sort((a, b) => a.as_of.localeCompare(b.as_of))) {
    out.push({key: 'stale:' + s.id, kind: 'stale', title: s.account || names[s.source] || platform(s.source), text: `持仓已 ${ageDays(s.as_of)} 天未更新`, action: '去同步', target: {page: 'sync', source: s.source}});
  }
  if (state.missing_valuations > 0) {
    out.push({key: 'value', kind: 'value', title: `${state.missing_valuations} 项缺少行情或汇率`, text: '合计和比例只算已估值部分', action: '去更新', target: {page: 'sync'}});
  }
  for (const h of state.holdings.filter((x) => x.pnl_needs_review && !x.hidden_by_default)) {
    out.push({key: 'review:' + h.id, kind: 'review', title: h.name === h.symbol ? h.symbol : `${h.symbol} · ${h.name}`, text: '数量有变化，成本待核对', action: '核对成本', target: {holding: h.id}});
  }
  return out;
}

// ---------- CSV (same columns and file name as the classic export) ----------
const CSV_COLUMNS = ['symbol', 'name', 'source', 'category', 'risk', 'currency', 'exposure', 'liquidity', 'quantity', 'value', 'cost', 'base_value', 'base_cost', 'unrealized', 'unrealized_percent', 'pnl_source', 'pnl_amount', 'pnl_currency', 'pnl_rate_estimated', 'pnl_needs_review', 'cost_source', 'cost_currency', 'cost_note', 'as_of', 'price_as_of', 'valuation_kind', 'price_source'];
export function downloadCsv(rows: Row[], base: string) {
  const content = '\ufeff' + CSV_COLUMNS.join(',') + '\r\n' + rows.map((r) => CSV_COLUMNS.map((k) => csvCell((r as any)[k])).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([content], {type: 'text/csv;charset=utf-8'}));
  const a = document.createElement('a');
  a.href = url;
  a.download = `持仓_${base}_${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

type Num = string | number | null | undefined;

const finite = (n: Num): n is string | number => n !== null && n !== undefined && n !== '' && Number.isFinite(Number(n));

// Reuse the formatter across holdings, chart labels and counter frames.
const formats = new Map<number, Intl.NumberFormat>();
export function fmt(n: Num, digits = 2) {
  if (!finite(n)) return '—';
  let format = formats.get(digits);
  if (!format) {
    format = new Intl.NumberFormat('zh-CN', {minimumFractionDigits: digits, maximumFractionDigits: digits});
    formats.set(digits, format);
  }
  return format.format(Number(n));
}
export const signed = (n: Num, digits = 2) => (finite(n) ? (Number(n) > 0 ? '+' : '') + fmt(n, digits) : '—');
export const pct = (n: Num, digits = 1) => (finite(n) ? fmt(n, digits) + '%' : '—');
export const signedPct = (n: Num, digits = 2) => (finite(n) ? signed(n, digits) + '%' : '—');
export const tone = (n: Num) => (!finite(n) || Number(n) === 0 ? '' : Number(n) > 0 ? 'gain' : 'loss');
export const num = (n: Num) => (finite(n) ? Number(n) : null);

/** Quantities keep the precision the source reported (up to 8 decimals). */
export function quantity(q: string | null | undefined) {
  if (q === null || q === undefined || q === '') return '未知';
  const decimals = Math.min(8, (String(q).split('.')[1] || '').length);
  return fmt(q, decimals);
}

export const day = (s?: string | null) => (s ? new Date(s).toLocaleDateString('zh-CN') : '—');
export const stamp = (s?: string | null) => (s ? new Date(s).toLocaleString('zh-CN', {month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false}) : '—');
export const clock = (d: Date) => d.toLocaleTimeString('zh-CN', {hour: '2-digit', minute: '2-digit', hour12: false});
export const ageDays = (s?: string | null) => (s ? Math.floor((Date.now() - new Date(s).getTime()) / 86400000) : 0);

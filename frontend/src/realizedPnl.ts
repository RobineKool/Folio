import {addDec, decToString, fmtUnitPrice, parseDecimal, subDec} from './abyss/pages/overview/costReconcile.ts';
import type {Row} from './main';

export type RealizedEntry = {
  id: string; version: string; name: string; amount: string; currency: string; day: string; note: string; edited: boolean;
  location: {holding_id: string; snapshot_id: string; symbol: string; category: string; source: string; account_id: string; account: string; partition_label: string} | null;
  sale: {quantity: string; price: string; fee: string; allocated_cost: string} | null;
};
export type SaveResult = {duplicate: true} | {entry: RealizedEntry};

type Origin = Pick<Row, 'source' | 'account' | 'account_id' | 'symbol' | 'partition_label'>;

/** Use the same local account suffix in the picker, saved records and edits, including closed positions. */
export function journalOrigins(rows: Origin[], entries: RealizedEntry[], names: Record<string, string>) {
  const groups = new Map<string, Set<string>>();
  const group = (h: Origin) => JSON.stringify([h.source, h.account.trim()]);
  function include(h: Origin) {
    if (!h.account_id) return;
    const key = group(h);
    if (!groups.has(key)) groups.set(key, new Set());
    groups.get(key)!.add(h.account_id);
  }
  rows.forEach(include);
  for (const entry of entries) if (entry.location) include(entry.location);
  const widths = new Map<string, number>();
  for (const [key, ids] of groups) {
    if (ids.size < 2) continue;
    const accounts = [...ids];
    let width = 6;
    while (new Set(accounts.map(id => id.slice(-width))).size < ids.size) width++;
    widths.set(key, width);
  }
  return (h: Origin, name?: string) => {
    const width = widths.get(group(h));
    // Keep the distinguishing part visible even when a narrow native select clips its text.
    const tag = width && h.account_id ? '#' + h.account_id.slice(-width) : '';
    return [tag, name, h.symbol, names[h.source] || h.source, h.account, h.partition_label].filter(Boolean).join(' · ');
  };
}

export const entryId = () => crypto.randomUUID().replaceAll('-', '');
export const localDay = () => {
  const d = new Date();
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
};

export function magnitude(raw: string) {
  const text = raw.trim();
  const value = /^(?:[0-9]+[.]?[0-9]*|[.][0-9]+)$/.test(text) ? parseDecimal(text) : null;
  return value ? decToString(value) : null;
}

export function netSale(gross: string | null | undefined, fee: string) {
  const amount = parseDecimal(gross), expenses = parseDecimal(magnitude(fee));
  return amount && expenses ? decToString(subDec(amount, expenses)) : null;
}

export function signedAmount(raw: string) {
  const n = parseDecimal(raw);
  return (n && n.value > 0n ? '+' : '') + fmtUnitPrice(raw);
}

export function realizedTotals(rows: RealizedEntry[], currency: string) {
  const selected = rows.filter(row => row.currency === currency);
  let gain = parseDecimal('0')!, loss = gain;
  for (const row of selected) {
    const value = parseDecimal(row.amount)!;
    if (value.value > 0n) gain = addDec(gain, value);
    else loss = addDec(loss, value);
  }
  return {selected, gain: decToString(gain), loss: decToString(loss), net: decToString(addDec(gain, loss))};
}

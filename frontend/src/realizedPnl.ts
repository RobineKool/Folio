import {addDec, decToString, fmtUnitPrice, parseDecimal, subDec} from './abyss/pages/overview/costReconcile.ts';
import type {Row} from './main';
import {accountTags} from './accountTags.ts';

export type RealizedEntry = {
  id: string; version: string; name: string; amount: string; currency: string; day: string; note: string; edited: boolean;
  location: {holding_id: string; snapshot_id: string; symbol: string; category: string; source: string; account_id: string; account: string; partition_label: string} | null;
  sale: {quantity: string; price: string; fee: string; allocated_cost: string} | null;
};
export type SaveResult = {duplicate: true} | {entry: RealizedEntry};

type Origin = Pick<Row, 'source' | 'account' | 'account_id' | 'symbol' | 'partition_label'>;

/** Use the same local account suffix in the picker, saved records and edits, including closed positions. */
export function journalOrigins(rows: Origin[], entries: RealizedEntry[], names: Record<string, string>) {
  const tag = accountTags([...rows, ...entries.flatMap(entry => entry.location || [])]);
  return (h: Origin, name?: string) => {
    // Keep the distinguishing part visible even when a narrow native select clips its text.
    return [tag(h), name, h.symbol, names[h.source] || h.source, h.account, h.partition_label].filter(Boolean).join(' · ');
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

// Valid currency codes are uppercase, including ALL (Albanian lek).
export const ALL_CURRENCIES = 'all';

function summarize(currency: string, rows: RealizedEntry[]) {
  let gain = parseDecimal('0')!, loss = gain;
  for (const row of rows) {
    const value = parseDecimal(row.amount)!;
    if (value.value > 0n) gain = addDec(gain, value);
    else loss = addDec(loss, value);
  }
  return {currency, gain: decToString(gain), loss: decToString(loss), net: decToString(addDec(gain, loss))};
}

export function realizedView(rows: RealizedEntry[], base: string, filter = base) {
  const groups = new Map<string, RealizedEntry[]>();
  for (const row of rows) {
    if (!groups.has(row.currency)) groups.set(row.currency, []);
    groups.get(row.currency)!.push(row);
  }
  const units = [base, ...[...groups.keys()].filter(unit => unit !== base).sort()];
  const all = filter === ALL_CURRENCIES;
  const selectedUnit = all || groups.has(filter) ? filter : base;
  // Preserve the API's global date order for the list. Only totals are grouped by currency.
  const selected = all ? rows : groups.get(selectedUnit) ?? [];
  const totals = all
    ? units.filter(unit => groups.has(unit)).map(unit => summarize(unit, groups.get(unit)!))
    : [summarize(selectedUnit, selected)];
  return {units, all, selectedUnit, selected, totals};
}

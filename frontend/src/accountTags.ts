import type {Row} from './main';

type Account = Pick<Row, 'account' | 'account_id'>;

/** Derive a display suffix from distinct local IDs, never from row order or a platform login. */
export function accountTags(accounts: Account[]) {
  const groups = new Map<string, Set<string>>();
  // Local account IDs are unique across platforms. Group by the name users see in the UI.
  const group = (h: Account) => h.account.trim().replace(/\s+/g, ' ').normalize();
  for (const h of accounts) {
    if (!h.account_id) continue;
    const key = group(h);
    if (!groups.has(key)) groups.set(key, new Set());
    groups.get(key)!.add(h.account_id);
  }
  const widths = new Map<string, number>();
  for (const [key, ids] of groups) {
    if (ids.size < 2) continue;
    const list = [...ids];
    let width = 6;
    while (new Set(list.map(id => id.slice(-width))).size < ids.size) width++;
    widths.set(key, width);
  }
  return (h: Account) => {
    const width = widths.get(group(h));
    return width && h.account_id ? '#' + h.account_id.slice(-width) : '';
  };
}

/** Resolve once before filtering, folding partitions or opening an editor. Keep the stored account name intact. */
export function withAccountTags(rows: Row[]) {
  const tag = accountTags(rows);
  return rows.map(h => {
    const accountTag = tag(h);
    return accountTag ? {...h, accountTag} : h;
  });
}

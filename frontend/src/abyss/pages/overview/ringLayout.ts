// Shared geometry for the ring and its labels. Keep leader turns outside the ring,
// including when neighbouring labels need to move apart.
export const RING = {radius: 94, stroke: 26, gap: 8, center: 120};
export const RING_VIEW = {left: 140, top: 25, scale: 260 / 240, width: 540};
const MAX_LABELS = 6;

type Group = {key: string; label: string; value: number; color: string};
export type RingSegment<T extends Group = Group> = {g: T; len: number; start: number; mid: number; i: number};
export type RingLabel = {key: string | null; text: string; share: number; color: string; mid: number; side: 1 | -1; y: number; small: boolean};
export type Point = [number, number];

export function ringSegments<T extends Group>(groups: T[], total: number): RingSegment<T>[] {
  let acc = 0;
  return groups.filter((g) => g.value > 0).map((g, i) => {
    const share = total ? g.value / total : 0;
    const gap = Math.min(RING.gap, share * 500);
    const seg = {g, len: share * 1000 - gap, start: acc * 360 - 90 + (gap / 1000) * 180, mid: (acc + share / 2) * 2 * Math.PI - Math.PI / 2, i};
    acc += share;
    return seg;
  });
}

/** At most six named labels plus one for the rest; both ends stay inside the label area. */
export function ringLabels(segs: RingSegment[], total: number): RingLabel[] {
  const named = segs.slice(0, segs.length > MAX_LABELS + 1 ? MAX_LABELS : segs.length);
  const rest = segs.slice(named.length);
  const out: RingLabel[] = named.map((s) => ({key: s.g.key, text: s.g.label, share: s.g.value / total, color: s.g.color, mid: s.mid, side: 1, y: 0, small: false}));
  if (rest.length) {
    const value = rest.reduce((n, s) => n + s.g.value, 0);
    const mid = (rest[0].mid + rest[rest.length - 1].mid) / 2;
    out.push({key: null, text: `其他 ${rest.length} 类`, share: value / total, color: '#7d96c6', mid, side: 1, y: 0, small: false});
  }
  for (const l of out) { l.side = Math.cos(l.mid) >= 0 ? 1 : -1; l.y = RING.center + Math.sin(l.mid) * 134; }
  for (const side of [1, -1] as const) {
    const list = out.filter((l) => l.side === side).sort((a, b) => a.y - b.y);
    const small = list.length > 4;
    const gap = small ? 30 : 56;
    list.forEach((l) => { l.small = small; l.y = Math.max(12, Math.min(240, l.y)); });
    for (let i = 1; i < list.length; i++) list[i].y = Math.max(list[i].y, list[i - 1].y + gap);
    if (list.length) list[list.length - 1].y = Math.min(240, list[list.length - 1].y);
    for (let i = list.length - 2; i >= 0; i--) list[i].y = Math.min(list[i].y, list[i + 1].y - gap);
  }
  return out;
}

export function leaderPoints(label: RingLabel, selected = false): Point[] {
  const {center: c, radius, stroke} = RING;
  const cos = Math.cos(label.mid), sin = Math.sin(label.mid);
  const start = radius + stroke / 2 + (selected ? 12 : 3);
  const elbow = 128;
  return [
    [c + cos * start, c + sin * start],
    [c + cos * elbow, c + sin * elbow],
    // Move horizontally out of the circle before following a displaced label.
    [c + label.side * 134, c + sin * elbow],
    [c + label.side * 146, label.y],
  ];
}

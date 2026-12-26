// Exact decimal arithmetic for quick cost reconciliation when holding quantity changes.
// Uses scaled BigInt so crypto fractions (e.g. 0.00425183 BTC) never pick up float noise.

type Dec = {value: bigint; scale: number};

const ZERO: Dec = {value: 0n, scale: 0};

function pow10(n: number): bigint {
  return 10n ** BigInt(n);
}

/** Parse a finite decimal string (including scientific notation like 1e-8). */
export function parseDecimal(raw: string | number | null | undefined): Dec | null {
  if (raw === null || raw === undefined) return null;
  const s = String(raw).trim();
  if (!s) return null;
  const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!match) return null;
  const sign = match[1] === '-' ? -1n : 1n;
  const intPart = match[2] ?? '';
  const fracPart = match[3] ?? match[4] ?? '';
  const exp = match[5] ? Number(match[5]) : 0;
  if (!Number.isSafeInteger(exp) || Math.abs(exp) > 100) return null;
  const digits = (intPart + fracPart).replace(/^0+(?=\d)/, '') || '0';
  let value = BigInt(digits) * sign;
  let scale = fracPart.length - exp;
  if (scale < 0) {
    value *= pow10(-scale);
    scale = 0;
  }
  return normalize(value, scale);
}

function normalize(value: bigint, scale: number): Dec {
  if (value === 0n) return ZERO;
  while (scale > 0 && value % 10n === 0n) {
    value /= 10n;
    scale -= 1;
  }
  return {value, scale};
}

function align(a: Dec, b: Dec): [bigint, bigint, number] {
  const scale = Math.max(a.scale, b.scale);
  return [a.value * pow10(scale - a.scale), b.value * pow10(scale - b.scale), scale];
}

export function compareDec(a: Dec, b: Dec): -1 | 0 | 1 {
  const [av, bv] = align(a, b);
  return av < bv ? -1 : av > bv ? 1 : 0;
}

export function addDec(a: Dec, b: Dec): Dec {
  const [av, bv, scale] = align(a, b);
  return normalize(av + bv, scale);
}

export function subDec(a: Dec, b: Dec): Dec {
  const [av, bv, scale] = align(a, b);
  return normalize(av - bv, scale);
}

export function mulDec(a: Dec, b: Dec): Dec {
  return normalize(a.value * b.value, a.scale + b.scale);
}

/** Divide a / b with half-up rounding to `decimals` decimal places. */
export function divDec(a: Dec, b: Dec, decimals: number): Dec {
  if (b.value === 0n) throw new RangeError('Division by zero');
  const negative = (a.value < 0n) !== (b.value < 0n);
  const numAbs = a.value < 0n ? -a.value : a.value;
  const denAbs = b.value < 0n ? -b.value : b.value;
  const shift = decimals + b.scale - a.scale;
  const scaledNum = shift >= 0 ? numAbs * pow10(shift) : numAbs;
  const scaledDen = shift >= 0 ? denAbs : denAbs * pow10(-shift);
  let q = scaledNum / scaledDen;
  const r = scaledNum % scaledDen;
  if (r * 2n >= scaledDen) q += 1n;
  return normalize(negative ? -q : q, decimals);
}

/** Format a Dec as a plain decimal string with no scientific notation or trailing zeros. */
export function decToString(d: Dec): string {
  if (d.value === 0n) return '0';
  const sign = d.value < 0n ? '-' : '';
  const digits = (d.value < 0n ? -d.value : d.value).toString();
  if (d.scale === 0) return sign + digits;
  if (digits.length <= d.scale) {
    return sign + '0.' + '0'.repeat(d.scale - digits.length) + digits;
  }
  const split = digits.length - d.scale;
  return sign + digits.slice(0, split) + '.' + digits.slice(split);
}

/** Pick sensible unit-cost rounding precision: 6 decimals for >= 1, up to 10 for sub-unit assets. */
function unitPrecision(rawTotal: Dec, qty: Dec): number {
  const absTotal = rawTotal.value < 0n ? {value: -rawTotal.value, scale: rawTotal.scale} : rawTotal;
  if (absTotal.value === 0n) return 2;
  const approx = Number(decToString(absTotal)) / Number(decToString(qty));
  if (!Number.isFinite(approx) || approx <= 0 || approx >= 1) return 6;
  const leadingZeros = Math.max(0, Math.floor(-Math.log10(approx)));
  return Math.min(100, Math.max(6, leadingZeros + 6));
}

export type ReconcileAction = 'add' | 'reduce';
export type ReduceMethod = 'diluted' | 'average';

export type ReconcileHolding = {
  is_receipt?: boolean;
  currency: string;
  quantity: string | null;
  cost_currency?: string;
  pnl_needs_review?: boolean;
  pnl_manual?: {
    mode: string;
    amount: string;
    currency: string;
    quantity?: string | null;
  } | null;
};

export type ReconcileContext = {
  action: ReconcileAction;
  isReceipt: boolean;
  prevQty: string;
  currQty: string;
  deltaQty: string;
  prevMode: 'unit_cost' | 'total_cost';
  prevTotalCost: string;
  prevUnitCost: string | null;
  currency: string;
};

export type ReconcileResult = {
  action: ReconcileAction;
  reduceMethod: ReduceMethod | null;
  /** Exact unit cost string suitable for POST /holdings/:id/cost with cost_mode='unit'. */
  unitCost: string;
  /** Exact remaining total cost string suitable for cost_mode='total'. */
  totalCost: string;
  /** Raw (unclamped) total cost before enforcing the non-negative floor. */
  rawTotalCost: string;
  /** Raw (unclamped) unit cost before enforcing the non-negative floor. */
  rawUnitCost: string;
  /** Trade notional = deltaQty * tradePrice (null when no trade price entered in average mode). */
  tradeAmount: string | null;
  /** Realized P&L reference on a reduction when sell price is known: deltaQty * (sellPrice - prevUnitCost). */
  realizedPnl: string | null;
  /** True when diluted remaining cost went below 0 and was clamped to 0. */
  clampedZero: boolean;
};

/**
 * Determine whether quick add/reduce cost reconciliation is available for this holding,
 * and reconstruct the exact pre-change baseline from `pnl_manual`.
 */
export function getReconcileContext(h: ReconcileHolding): ReconcileContext | null {
  if (!h.pnl_needs_review || !h.pnl_manual) return null;
  if (h.cost_currency && h.cost_currency !== h.currency) return null;
  if (h.pnl_manual.currency !== h.currency) return null;
  if (h.pnl_manual.mode !== 'unit_cost' && h.pnl_manual.mode !== 'total_cost') return null;

  const prevQty = parseDecimal(h.pnl_manual.quantity);
  const currQty = parseDecimal(h.quantity);
  const prevAmount = parseDecimal(h.pnl_manual.amount);
  if (!prevQty || !currQty || !prevAmount) return null;
  if (compareDec(prevQty, ZERO) < 0 || compareDec(currQty, ZERO) <= 0 || compareDec(prevAmount, ZERO) < 0) return null;

  const cmp = compareDec(currQty, prevQty);
  if (cmp === 0) return null;

  const action: ReconcileAction = cmp > 0 ? 'add' : 'reduce';
  const deltaQty = cmp > 0 ? subDec(currQty, prevQty) : subDec(prevQty, currQty);

  let prevTotalDec: Dec;
  let prevUnitDec: Dec | null;
  if (h.pnl_manual.mode === 'unit_cost') {
    prevUnitDec = prevAmount;
    prevTotalDec = mulDec(prevAmount, prevQty);
  } else {
    prevTotalDec = prevAmount;
    prevUnitDec = compareDec(prevQty, ZERO) > 0 ? divDec(prevAmount, prevQty, unitPrecision(prevAmount, prevQty)) : null;
  }

  return {
    action,
    isReceipt: h.is_receipt === true,
    prevQty: decToString(prevQty),
    currQty: decToString(currQty),
    deltaQty: decToString(deltaQty),
    prevMode: h.pnl_manual.mode,
    prevTotalCost: decToString(prevTotalDec),
    prevUnitCost: prevUnitDec ? decToString(prevUnitDec) : null,
    currency: h.currency,
  };
}

/**
 * Compute updated cost basis from the detected add/reduce quantity change and user-entered average trade price.
 * Returns null if a required trade price is missing or invalid (negative / non-numeric).
 */
export function calculateReconcileCost(
  ctx: ReconcileContext,
  tradePriceRaw: string,
  reduceMethod: ReduceMethod = 'diluted',
): ReconcileResult | null {
  const prevTotal = parseDecimal(ctx.prevTotalCost)!;
  const currQty = parseDecimal(ctx.currQty)!;
  const deltaQty = parseDecimal(ctx.deltaQty)!;
  const trimmed = tradePriceRaw.trim();
  const tradePrice = trimmed.length <= 256 ? parseDecimal(trimmed) : null;

  if (trimmed !== '' && (!tradePrice || compareDec(tradePrice, ZERO) < 0)) {
    return null;
  }

  if (ctx.action === 'add') {
    if (!tradePrice) return null;
    const tradeAmount = mulDec(deltaQty, tradePrice);
    const total = addDec(prevTotal, tradeAmount);
    const unit = divDec(total, currQty, unitPrecision(total, currQty));
    const totalStr = decToString(total);
    const unitStr = decToString(unit);
    return {
      action: 'add',
      reduceMethod: null,
      unitCost: unitStr,
      totalCost: totalStr,
      rawTotalCost: totalStr,
      rawUnitCost: unitStr,
      tradeAmount: decToString(tradeAmount),
      realizedPnl: null,
      clampedZero: false,
    };
  }

  // ctx.action === 'reduce' (implies prevQty > currQty > 0, so prevUnitCost is guaranteed non-null)
  const prevUnit = parseDecimal(ctx.prevUnitCost)!;
  const tradeAmount = tradePrice ? mulDec(deltaQty, tradePrice) : null;
  const averageTotal = ctx.prevMode === 'unit_cost'
    ? mulDec(prevUnit, currQty)
    : remainingAverageCost(prevTotal, currQty, parseDecimal(ctx.prevQty)!);
  const realizedPnl = tradeAmount && !ctx.isReceipt ? subDec(tradeAmount, subDec(prevTotal, averageTotal)) : null;

  if (reduceMethod === 'average') {
    const totalStr = decToString(averageTotal);
    const unitStr = decToString(prevUnit);
    return {
      action: 'reduce',
      reduceMethod: 'average',
      unitCost: unitStr,
      totalCost: totalStr,
      rawTotalCost: totalStr,
      rawUnitCost: unitStr,
      tradeAmount: tradeAmount ? decToString(tradeAmount) : null,
      realizedPnl: realizedPnl ? decToString(realizedPnl) : null,
      clampedZero: false,
    };
  }

  // Diluted cost (摊薄成本): newTotal = prevTotal - deltaQty * sellPrice
  if (!tradePrice || !tradeAmount) return null;
  const rawTotal = subDec(prevTotal, tradeAmount);
  const rawUnit = divDec(rawTotal, currQty, unitPrecision(rawTotal, currQty));
  const clampedZero = compareDec(rawTotal, ZERO) < 0;
  const total = clampedZero ? ZERO : rawTotal;
  const unit = clampedZero ? ZERO : rawUnit;

  return {
    action: 'reduce',
    reduceMethod: 'diluted',
    unitCost: decToString(unit),
    totalCost: decToString(total),
    rawTotalCost: decToString(rawTotal),
    rawUnitCost: decToString(rawUnit),
    tradeAmount: decToString(tradeAmount),
    realizedPnl: realizedPnl ? decToString(realizedPnl) : null,
    clampedZero,
  };
}

export function isValidNonNegativeDecimal(raw: string): boolean {
  const trimmed = raw.trim();
  if (trimmed === '') return true;
  if (trimmed.length > 256) return false;
  const parsed = parseDecimal(trimmed);
  return parsed !== null && compareDec(parsed, ZERO) >= 0;
}

/** Use the API's 35-digit budget when a proportion has a recurring decimal. */
function remainingAverageCost(prevTotal: Dec, currQty: Dec, prevQty: Dec): Dec {
  const numerator = mulDec(prevTotal, currQty);
  const whole = numerator.value * pow10(prevQty.scale) / (prevQty.value * pow10(numerator.scale));
  const decimals = Math.max(0, 35 - (whole === 0n ? 0 : whole.toString().length));
  const result = divDec(numerator, prevQty, decimals);
  // Preserve an out-of-range nonzero amount so the save guard can explain it.
  return result.value === 0n && numerator.value !== 0n ? divDec(numerator, prevQty, 110) : result;
}

export function costToSave(ctx: ReconcileContext, result: ReconcileResult) {
  const total = parseDecimal(result.totalCost)!;
  const unit = parseDecimal(result.unitCost)!;
  const fits = (d: Dec) => Math.max(d.scale, d.value.toString().length) <= 35;
  if (!fits(total)) return null;
  if (fits(unit) && compareDec(mulDec(unit, parseDecimal(ctx.currQty)!), total) === 0) {
    return {cost_mode: 'unit', cost: result.unitCost} as const;
  }
  return {cost_mode: 'total', cost: result.totalCost} as const;
}

/** Group whole digits while keeping the decimals actually used for reconciliation. */
export function fmtUnitPrice(raw: string | number | null | undefined): string {
  const value = parseDecimal(raw);
  if (!value) return '—';
  const [whole, fraction = ''] = decToString(value).split('.');
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + fraction.padEnd(2, '0');
}

export function convertManualCost(input: string, quantity: string | null, to: 'unit' | 'total'): string {
  const cost = parseDecimal(input);
  const qty = parseDecimal(quantity);
  if (!cost || !qty || qty.value <= 0n) return input;
  return decToString(to === 'total' ? mulDec(cost, qty) : remainingAverageCost(cost, {value: 1n, scale: 0}, qty));
}

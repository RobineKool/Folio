import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {calculateReconcileCost, costToSave, fmtUnitPrice, getReconcileContext, isValidNonNegativeDecimal} from '../src/abyss/pages/overview/costReconcile.ts';

test('detects add position from unit_cost manual baseline and preserves exact crypto decimals', () => {
  const ctx = getReconcileContext({
    currency: 'USD',
    quantity: '0.00675183',
    pnl_needs_review: true,
    pnl_manual: {mode: 'unit_cost', amount: '60000', currency: 'USD', quantity: '0.00425183'},
  });
  assert.deepEqual(ctx, {
    action: 'add',
    isReceipt: false,
    prevQty: '0.00425183',
    currQty: '0.00675183',
    deltaQty: '0.0025',
    prevMode: 'unit_cost',
    prevTotalCost: '255.1098',
    prevUnitCost: '60000',
    currency: 'USD',
  });

  const result = calculateReconcileCost(ctx, '80000');
  assert.ok(result);
  assert.equal(result.action, 'add');
  assert.equal(result.tradeAmount, '200');
  assert.equal(result.totalCost, '455.1098');
  // 455.1098 / 0.00675183 = 67405.39972126...
  assert.equal(result.unitCost, '67405.399721');
  assert.equal(result.clampedZero, false);
});

test('receipt units can be reconciled without deriving a sale or reference P&L', () => {
  const h = {is_receipt: true, icon: 'asset', currency: 'USD', quantity: '1', pnl_needs_review: true,
    pnl_manual: {mode: 'total_cost', amount: '20', currency: 'USD', quantity: '2'}};
  const ctx = getReconcileContext(h);
  assert.equal(ctx.isReceipt, true);
  for (const method of ['average', 'diluted']) {
    assert.equal(calculateReconcileCost(ctx, '15', method).realizedPnl, null);
  }
  assert.equal(calculateReconcileCost(ctx, '', 'average').totalCost, '10');
  const asset = getReconcileContext({...h, is_receipt: false, icon: 'receipt', symbol: 'RECEIPT'});
  assert.equal(calculateReconcileCost(asset, '15', 'average').realizedPnl, '5');
});

test('detects add position from total_cost baseline using true pre-change quantity', () => {
  const ctx = getReconcileContext({
    currency: 'USD',
    quantity: '15',
    pnl_needs_review: true,
    pnl_manual: {mode: 'total_cost', amount: '1000', currency: 'USD', quantity: '10'},
  });
  assert.ok(ctx);
  assert.equal(ctx.action, 'add');
  assert.equal(ctx.deltaQty, '5');
  assert.equal(ctx.prevUnitCost, '100');
  assert.equal(ctx.prevTotalCost, '1000');

  const result = calculateReconcileCost(ctx, '130');
  assert.ok(result);
  assert.equal(result.totalCost, '1650');
  assert.equal(result.unitCost, '110');
});

test('supports zero-price add (e.g. staking reward or stock dividend) and zero previous quantity', () => {
  const rewardCtx = getReconcileContext({
    currency: 'USD',
    quantity: '12',
    pnl_needs_review: true,
    pnl_manual: {mode: 'unit_cost', amount: '120', currency: 'USD', quantity: '10'},
  });
  assert.ok(rewardCtx);
  const rewardRes = calculateReconcileCost(rewardCtx, '0');
  assert.ok(rewardRes);
  assert.equal(rewardRes.totalCost, '1200');
  assert.equal(rewardRes.unitCost, '100');

  const fromZeroCtx = getReconcileContext({
    currency: 'USD',
    quantity: '4',
    pnl_needs_review: true,
    pnl_manual: {mode: 'total_cost', amount: '0', currency: 'USD', quantity: '0'},
  });
  assert.ok(fromZeroCtx);
  assert.equal(fromZeroCtx.action, 'add');
  assert.equal(fromZeroCtx.prevUnitCost, null);
  const fromZeroRes = calculateReconcileCost(fromZeroCtx, '150');
  assert.ok(fromZeroRes);
  assert.equal(fromZeroRes.totalCost, '600');
  assert.equal(fromZeroRes.unitCost, '150');
});

test('detects reduce position and computes diluted cost, negative clamp, and moving-average cost', () => {
  const ctx = getReconcileContext({
    currency: 'USD',
    quantity: '6',
    pnl_needs_review: true,
    pnl_manual: {mode: 'unit_cost', amount: '150', currency: 'USD', quantity: '10'},
  });
  assert.ok(ctx);
  assert.equal(ctx.action, 'reduce');
  assert.equal(ctx.deltaQty, '4');
  assert.equal(ctx.prevTotalCost, '1500');

  // Profitable sell lowers diluted cost: (1500 - 4 * 180) / 6 = 780 / 6 = 130
  const dilutedProfit = calculateReconcileCost(ctx, '180', 'diluted');
  assert.ok(dilutedProfit);
  assert.equal(dilutedProfit.totalCost, '780');
  assert.equal(dilutedProfit.unitCost, '130');
  assert.equal(dilutedProfit.realizedPnl, '120');
  assert.equal(dilutedProfit.clampedZero, false);

  // Loss sell raises diluted cost: (1500 - 4 * 120) / 6 = 1020 / 6 = 170
  const dilutedLoss = calculateReconcileCost(ctx, '120', 'diluted');
  assert.ok(dilutedLoss);
  assert.equal(dilutedLoss.totalCost, '1020');
  assert.equal(dilutedLoss.unitCost, '170');
  assert.equal(dilutedLoss.realizedPnl, '-120');

  // Selling above entire principal clamps remaining cost to 0 while keeping raw values for explanation
  const recouped = calculateReconcileCost(ctx, '400', 'diluted');
  assert.ok(recouped);
  assert.equal(recouped.clampedZero, true);
  assert.equal(recouped.rawTotalCost, '-100');
  assert.equal(recouped.totalCost, '0');
  assert.equal(recouped.unitCost, '0');
  assert.equal(recouped.realizedPnl, '1000');

  // Moving-average method keeps original unit cost even without a sell price, and reports P&L if provided
  const avgNoPrice = calculateReconcileCost(ctx, '', 'average');
  assert.ok(avgNoPrice);
  assert.equal(avgNoPrice.unitCost, '150');
  assert.equal(avgNoPrice.totalCost, '900');
  assert.equal(avgNoPrice.realizedPnl, null);

  const avgWithPrice = calculateReconcileCost(ctx, '180', 'average');
  assert.ok(avgWithPrice);
  assert.equal(avgWithPrice.unitCost, '150');
  assert.equal(avgWithPrice.totalCost, '900');
  assert.equal(avgWithPrice.realizedPnl, '120');
});

test('keeps precision for sub-unit crypto prices and rejects invalid inputs or ineligible holdings', () => {
  const ctx = getReconcileContext({
    currency: 'USD',
    quantity: '2000',
    pnl_needs_review: true,
    pnl_manual: {mode: 'unit_cost', amount: '0.0045', currency: 'USD', quantity: '1000'},
  });
  assert.ok(ctx);
  const res = calculateReconcileCost(ctx, '0.0055');
  assert.ok(res);
  assert.equal(res.unitCost, '0.005');
  assert.equal(res.totalCost, '10');
  assert.equal(fmtUnitPrice('0.004521'), '0.004521');

  assert.equal(calculateReconcileCost(ctx, ''), null);
  assert.equal(calculateReconcileCost(ctx, '-1'), null);
  assert.equal(calculateReconcileCost(ctx, 'abc'), null);
  assert.equal(isValidNonNegativeDecimal(''), true);
  assert.equal(isValidNonNegativeDecimal('0'), true);
  assert.equal(isValidNonNegativeDecimal('-0.1'), false);

  assert.equal(getReconcileContext({currency: 'USD', quantity: '10', pnl_needs_review: false, pnl_manual: {mode: 'unit_cost', amount: '100', currency: 'USD', quantity: '5'}}), null);
  assert.equal(getReconcileContext({currency: 'USD', quantity: '10', pnl_needs_review: true, pnl_manual: {mode: 'amount', amount: '50', currency: 'USD', quantity: '5'}}), null);
  assert.equal(getReconcileContext({currency: 'USD', quantity: '10', pnl_needs_review: true, pnl_manual: {mode: 'unit_cost', amount: '100', currency: 'USD', quantity: '10'}}), null);
  assert.equal(getReconcileContext({currency: 'USD', quantity: '10', pnl_needs_review: true, pnl_manual: {mode: 'unit_cost', amount: '100', currency: 'USD', quantity: null}}), null);
  assert.equal(getReconcileContext({currency: 'USD', quantity: '0', pnl_needs_review: true, pnl_manual: {mode: 'unit_cost', amount: '100', currency: 'USD', quantity: '5'}}), null);
  assert.equal(getReconcileContext({currency: 'USD', cost_currency: 'USDT', quantity: '10', pnl_needs_review: true, pnl_manual: {mode: 'unit_cost', amount: '100', currency: 'USD', quantity: '5'}}), null);
});

test('attention strip uses an equal-width CSS grid instead of flex-grow rows', () => {
  const overviewCss = readFileSync(new URL('../src/abyss/styles/overview.css', import.meta.url), 'utf8');
  const responsiveCss = readFileSync(new URL('../src/abyss/styles/responsive.css', import.meta.url), 'utf8');
  assert.match(overviewCss, /\.alert ul\s*\{\s*display:\s*grid;\s*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\);/);
  assert.doesNotMatch(overviewCss, /\.alert\.is-open li\s*\{\s*flex:/);
  assert.match(responsiveCss, /\.alert ul\s*\{[^}]*grid-template-columns:\s*repeat\(auto-fill,\s*minmax\(min\(260px,\s*100%\),\s*1fr\)\)/);
  assert.doesNotMatch(responsiveCss, /\.alert li,\s*\.alert\.is-open li\s*\{/);
});

test('preserves the total shown in the preview when the unit price is recurring', () => {
  const ctx = getReconcileContext({currency: 'USD', quantity: '3000000', pnl_needs_review: true,
    pnl_manual: {currency: 'USD', quantity: '2000000', mode: 'total_cost', amount: '1000000'}});
  const calc = calculateReconcileCost(ctx, '0');
  assert.deepEqual(costToSave(ctx, calc), {cost_mode: 'total', cost: '1000000'});
});

test('average-cost reductions use the original total before rounding, including reference profit', () => {
  const ctx = getReconcileContext({currency: 'USD', quantity: '2000000000', pnl_needs_review: true,
    pnl_manual: {currency: 'USD', quantity: '3000000000', mode: 'total_cost', amount: '1'}});
  const calc = calculateReconcileCost(ctx, '1e-9', 'average');
  assert.equal(calc.totalCost, '0.' + '6'.repeat(34) + '7');
  assert.equal(calc.realizedPnl, calc.totalCost);
  assert.deepEqual(costToSave(ctx, calc), {cost_mode: 'total', cost: calc.totalCost});
});

test('keeps tiny totals and rejects costs outside the API precision', () => {
  const ctx = getReconcileContext({currency: 'USD', quantity: '3', pnl_needs_review: true,
    pnl_manual: {currency: 'USD', quantity: '2', mode: 'unit_cost', amount: '0.00000000001'}});
  const calc = calculateReconcileCost(ctx, '1e-11');
  assert.equal(calc.totalCost, '0.00000000003');
  assert.equal(costToSave(ctx, calc).cost, '0.00000000001');
  assert.equal(costToSave(ctx, calculateReconcileCost(ctx, '1e50')), null);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import {archivedPartition} from '../src/legacySources.ts';

test('archived labels never leak into matching third party or current scope IDs', () => {
  const row = {source:'custom.org.folio.bybit.accounts', partition_id:'fund', protocol:2};
  assert.equal(archivedPartition(row), '资金账户');
  assert.equal(archivedPartition({...row, protocol:3}), 'fund');
  assert.equal(archivedPartition({...row, source:'custom.example.foreign'}), 'fund');
  assert.equal(archivedPartition({...row, partition_id:'desktop_us_stocks'}), 'desktop_us_stocks');
  assert.equal(archivedPartition({source:'usmart', partition_id:'desktop_usd_cash'}), '桌面美元现金');
});

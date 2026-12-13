import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';

const code = ts.transpileModule(readFileSync(new URL('../src/uiPreference.ts', import.meta.url), 'utf8'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
}).outputText;

function setup(href = 'http://localhost:8799/', blocked = false) {
  const saved = new Map(), session = new Map(), actions = [];
  const storage = map => ({
    getItem: key => { if (blocked) throw new Error('storage disabled'); return map.get(key) ?? null; },
    setItem: (key, value) => { if (blocked) throw new Error('storage disabled'); map.set(key, value); },
    removeItem: key => map.delete(key),
  });
  const location = {href, reload: () => actions.push('reload'), replace: url => { actions.push(url); location.href = url; }};
  const context = {exports: {}, URL, location, localStorage: storage(saved), sessionStorage: storage(session),
    history: {state: null, replaceState: (_state, _title, url) => { location.href = url; }}};
  vm.runInNewContext(code, context);
  return {ui: context.exports, saved, session, actions, location};
}

test('new UI is the default and an explicit URL overrides the saved choice', () => {
  const a = setup();
  assert.equal(a.ui.readUiChoice(), 'new');
  a.saved.set('folio-ui', 'classic');
  assert.equal(a.ui.readUiChoice(), 'classic');
  a.location.href = 'http://localhost:8799/?ui=new&welcome#overview';
  assert.equal(a.ui.readUiChoice(), 'new');
  assert.equal(a.saved.get('folio-ui'), 'new');
  assert.equal(new URL(a.location.href).searchParams.has('ui'), false);
  assert.equal(new URL(a.location.href).searchParams.has('welcome'), true);
});

test('automatic fallback lasts one load without changing the saved preference', () => {
  const a = setup();
  a.saved.set('folio-ui', 'new');
  a.ui.fallBackOnce();
  assert.deepEqual(a.actions, ['reload']);
  assert.equal(a.ui.readUiChoice(), 'classic');
  assert.equal(a.ui.readUiChoice(), 'new');
  assert.equal(a.saved.get('folio-ui'), 'new');
});

test('blocked storage falls back through the URL instead of repeatedly reloading the new UI', () => {
  const a = setup('http://localhost:8799/#overview', true);
  a.ui.fallBackOnce();
  assert.equal(a.actions.length, 1);
  assert.equal(new URL(a.actions[0]).searchParams.get('ui'), 'classic');
  assert.equal(a.ui.readUiChoice(), 'classic');
});

test('explicit switching still works without storage and clears the old page', () => {
  for (const choice of ['new', 'classic']) {
    const a = setup('http://localhost:8799/#analysis', true);
    a.ui.switchUi(choice);
    const target = new URL(a.actions[0]);
    assert.equal(target.searchParams.get('ui'), choice);
    assert.equal(target.hash, '');
    assert.equal(a.ui.readUiChoice(), choice);
  }
});

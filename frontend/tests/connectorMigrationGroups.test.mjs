import {before,after,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,configurationAccount,configurationAccounts,ConnectorMigration,migrationReviewPending,migrationChoicesAfterChange;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({configurationAccount,configurationAccounts}=await server.ssrLoadModule('/src/connectorConfig.ts'));
 ({ConnectorMigration,migrationReviewPending,migrationChoicesAfterChange}=await server.ssrLoadModule('/src/ConnectorMigration.tsx'));
});
after(async()=>{await server?.close()});

test('historical account aliases redirect configuration without losing account records',()=>{
 const accounts=[{id:'main',platform_id:'third.party',name:'Main'},{id:'old',platform_id:'third.party',name:'History',connector_account_alias:'main'},
  {id:'foreign',platform_id:'different.party',name:'Other'}];
 assert.deepEqual(configurationAccounts(accounts,'third.party').map(a=>a.id),['main']);
 assert.equal(configurationAccount(accounts,'old'),'main');assert.equal(configurationAccount(accounts,'main'),'main');
 assert.equal(configurationAccount(accounts,''),'');assert.equal(accounts.length,3);
});

test('a split historical container stays readonly and does not choose one credential family implicitly',()=>{
 const accounts=[{id:'old',platform_id:'third.party',connector_migration_targets:[{account_id:'one',partitions:['first']},{account_id:'two',partitions:['second']}]},
  {id:'one',platform_id:'third.party'},{id:'two',platform_id:'third.party'}];
 assert.deepEqual(configurationAccounts(accounts,'third.party').map(a=>a.id),['one','two']);
 assert.equal(configurationAccount(accounts,'old'),'');assert.equal(configurationAccount(accounts,'two'),'two');
 const value={accounts:1,snapshots:2,connections:2,created_accounts:2,scheduled:0,
  partition_associations:[{id:'old',name:'Original',partitions:['first'],target:'one',target_name:'Family one'},
   {id:'old',name:'Original',partitions:['second'],target:'two',target_name:'Family two'}]};
 const html=renderToStaticMarkup(createElement(ConnectorMigration,{value,accepted:false,onAccept:()=>{}}));
 assert.match(html,/Original（first）.*Family one/);assert.match(html,/Original（second）.*Family two/);
 assert.match(html,/2 个迁移账户记录/);
});

test('earlier credential histories are disclosed as archived without creating a task for every old Key',()=>{
 const value={accounts:1,snapshots:3,connections:1,scheduled:1,archived_snapshots:2,
  partition_associations:[{id:'old',name:'Original',partitions:['same'],target:'history',target_name:'Earlier source',history_only:true,reference_missing:true,
   first_as_of:'2026-09-01T00:00:00Z',last_as_of:'2026-09-03T00:00:00Z'}]};
 const html=renderToStaticMarkup(createElement(ConnectorMigration,{value,accepted:false,onAccept:()=>{}}));
 assert.match(html,/Original（same）.*Earlier source/);assert.match(html,/旧来源历史/);
 assert.match(html,/2 条较早来源记录仅保留历史及原人工设置/);assert.match(html,/不为每个旧 Key 重建任务/);
 assert.match(html,/2026\/9\/1/);assert.match(html,/2026\/9\/3/);
 assert.match(html,/原凭证引用未记录/);
});

test('migration consent discloses the exact historical-account associations and credential renewal',()=>{
 const value={accounts:2,snapshots:5,connections:2,scheduled:2,associated_accounts:1,credentials_review_required:true,legacy_key_required:true,
  account_associations:[{id:'main',name:'Primary',target:'main',range:'Scope A'},{id:'old',name:'Historical',target:'main',range:'Scope B'}]};
 const html=renderToStaticMarkup(createElement(ConnectorMigration,{value,accepted:false,onAccept:()=>{}}));
 assert.match(html,/Historical（Scope B）.*Primary/);assert.match(html,/历史归属和原账户名称保留/);
 assert.match(html,/旧凭证仅加密保留为迁移记录/);assert.match(html,/重新填写凭证/);assert.match(html,/2 个原同步计划暂不恢复/);
 assert.match(html,/旧持仓对应的 Key/);assert.match(html,/可以更换同一账户的 Key/);
 assert.match(html,/每个迁移连接/);assert.match(html,/该连接完成稳定身份核对/);assert.match(html,/其他迁移连接仍须单独核对/);
 assert.doesNotMatch(html,/checked=""/);
});

test('association display escapes names and remains optional for other migration formats',()=>{
 const value={accounts:1,snapshots:1,connections:1,scheduled:0};
 const previous=renderToStaticMarkup(createElement(ConnectorMigration,{value,accepted:false,onAccept:()=>{}}));
 assert.doesNotMatch(previous,/旧凭证仅|<ul>/);
 const grouped={...value,associated_accounts:1,account_associations:[{id:'main',name:'<img>',target:'main'},
  {id:'old',name:'<script>',target:'main'}]};
 const html=renderToStaticMarkup(createElement(ConnectorMigration,{value:grouped,accepted:true,onAccept:()=>{}}));
 assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>|<img>/);
});

const issueValue={accounts:2,snapshots:5,connections:2,scheduled:0,ready:false,issues:[{
 id:'manual',label:'<AAPL> 的人工设置',description:'选择对应的旧行身份',selected:null,
 options:[{id:'fresh',label:'重新核对',description:'保留旧设置为历史'},
  {id:'old',label:'沿用旧股票',description:'人工成本价 5 USD <script>；旧快照成本不跨新快照沿用'}]}]};
function renderChoice(value,choices={},extra={}){return renderToStaticMarkup(createElement(ConnectorMigration,
 {value,choices,accepted:false,onAccept:()=>{},onChoice:()=>{},onReview:()=>{},...extra}))}

test('unresolved migration disables consent until the changed choices have been preflighted',()=>{
 const html=renderChoice(issueValue);
 assert.match(html,/请选择如何处理/);assert.match(html,/请完成选择并更新预检/);
 assert.match(html,/<input[^>]+disabled=""/);assert.match(html,/<button[^>]+disabled=""[^>]*>更新迁移预检/);
 const changed=renderChoice(issueValue,{manual:'old'});
 assert.match(changed,/人工成本价 5 USD &lt;script&gt;/);assert.doesNotMatch(changed,/<script>/);
 assert.match(changed,/<input[^>]+disabled=""/);assert.doesNotMatch(changed,/<button[^>]+disabled=""[^>]*>更新迁移预检/);
});

test('changing a previously approved choice blocks install and consent until another preflight',()=>{
 const value={...issueValue,ready:true,issues:issueValue.issues.map(issue=>({...issue,selected:'old'}))};
 assert.equal(migrationReviewPending(value,{manual:'old'}),false);
 assert.equal(migrationReviewPending(value,{manual:'fresh'}),true);
 assert.equal(migrationReviewPending(value,{}),true);
 const html=renderChoice(value,{manual:'old'});
 assert.match(html,/选择已通过预检/);assert.doesNotMatch(html,/<input[^>]+disabled=""/);
 const changed=renderChoice(value,{manual:'fresh'});
 assert.match(changed,/保留旧设置为历史/);assert.match(changed,/<input[^>]+disabled=""/);
 const busy=renderChoice(value,{manual:'old'},{busy:true});
 assert.match(busy,/<select[^>]+disabled=""/);assert.match(busy,/<input[^>]+disabled=""/);
});

test('every issue must be resolved and other migration formats do not acquire a new gate',()=>{
 const value={...issueValue,issues:[...issueValue.issues,{...issueValue.issues[0],id:'another',selected:'fresh'}]};
 assert.equal(migrationReviewPending(value,{another:'fresh'}),true);
 assert.equal(migrationReviewPending(null),false);
 assert.equal(migrationReviewPending({accounts:1}),false);
 assert.equal(migrationReviewPending({ready:true,issues:[]}),false);
});

test('tasks omitted by explicit selection are disclosed as retained configuration history',()=>{
 const value={accounts:1,snapshots:3,connections:1,scheduled:3,deferred_tasks:2,ready:true,issues:[]};
 const html=renderChoice(value);
 assert.match(html,/2 个未采用的旧任务配置仅作为账户迁移记录保留/);
 assert.match(html,/3 个原同步计划暂不恢复/);
 assert.doesNotMatch(html,/请完成选择/);
});

test('changing an ownership decision clears downstream choices but retains other ownership decisions',()=>{
 const value={issues:[{id:'owner',reset_review:true},{id:'global',reset_review:true},{id:'manual'},{id:'duplicate'}]};
 const choices={owner:'first',global:'second',manual:'old-row',duplicate:'old-task'};
 assert.deepEqual(migrationChoicesAfterChange(value,choices,'owner','separate'),{owner:'separate',global:'second'});
 assert.deepEqual(migrationChoicesAfterChange(value,choices,'manual','fresh'),{...choices,manual:'fresh'});
 assert.deepEqual(choices,{owner:'first',global:'second',manual:'old-row',duplicate:'old-task'});
 assert.deepEqual(migrationChoicesAfterChange(undefined,{},'one','two'),{one:'two'});
});

test('ownership preflight discloses pending mappings and global plans retained without an account',()=>{
 const value={accounts:3,snapshots:5,connections:2,scheduled:4,deferred_global_tasks:1,pending_mappings:2,ready:false,issues:[]};
 const html=renderChoice(value);
 assert.match(html,/2 项账户或任务归属尚待确认/);assert.match(html,/更新预检，再统计连接和处理剩余冲突/);
 assert.match(html,/1 个未指定账户的旧全局任务仅作为平台迁移记录保留/);
 assert.match(html,/<input[^>]+disabled=""/);
});

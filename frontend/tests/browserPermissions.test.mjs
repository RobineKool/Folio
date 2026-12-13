import {syntheticBrowserManifest} from './fixtures/browserConsent.mjs';
import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,ConnectorPermissions,BrowserActionConsent,BrowserSessionOptions;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({ConnectorPermissions}=await server.ssrLoadModule('/src/ConnectorPermissions.tsx'));
 ({BrowserActionConsent,BrowserSessionOptions}=await server.ssrLoadModule('/src/BrowserSessionOptions.tsx'));
});
after(async()=>{await server?.close()});


function render(manifest,method){return renderToStaticMarkup(createElement(ConnectorPermissions,{manifest,method}))}

test('browser consent displays the complete request policy and meaningful data/control purposes',()=>{
 const html=render(syntheticBrowserManifest(),'web');
 assert.match(html,/合成网页持仓 · 浏览器访问/);assert.ok(html.includes('https://account.example.test'));
 assert.ok(html.includes('https://static.example.test'));assert.match(html,/查看 3 项网页请求范围/);
 assert.match(html,/POST/);assert.ok(html.includes('/login'));assert.match(html,/仅手动登录期间/);
 assert.match(html,/不发送登录凭证/);assert.match(html,/使用此网站的登录状态/);
 assert.match(html,/可变表单字段：nonce/);assert.match(html,/固定表单字段：action=read/);
 assert.match(html,/Cookie 域：account.example.test/);assert.match(html,/浏览器存储来源：https:/);
 assert.match(html,/读取基金名称和市值/);assert.match(html,/最多 50 行、每行 2 个字段/);
 assert.match(html,/下一页：调用控件/);assert.match(html,/资产列表：滚动指定列表（向后 600 px）/);
 assert.match(html,/本机加密保存/);assert.match(html,/不进入便携备份/);assert.match(html,/不跟随重定向/);
 assert.doesNotMatch(html,/读取本次文件|browser\.read|browser\.invoke/);
});

test('method-specific consent excludes unrelated browser methods and file scopes',()=>{
 const manifest=syntheticBrowserManifest();
 manifest.methods.other=structuredClone(manifest.methods.web);
 manifest.methods.other.label='另一网页';manifest.methods.other.browser.network.rules.page.origin='https://other.example.test';
 const selected=render(manifest,'web');assert.doesNotMatch(selected,/另一网页|other.example.test/);
 const file=render(manifest,'file');assert.match(file,/读取本次文件/);assert.doesNotMatch(file,/浏览器访问|account.example.test/);
 const all=render(manifest);assert.match(all,/另一网页/);assert.match(all,/读取本次文件/);
});

test('passive control selection does not imply consent to invoke or scroll',()=>{
 const manifest=syntheticBrowserManifest();manifest.operations.next.capability='browser.controls';
 manifest.methods.web.operations=['read','next'];
 const html=render(manifest,'web');assert.match(html,/下一页：仅识别控件/);
 assert.doesNotMatch(html,/调用控件|滚动指定列表/);
});

test('public browser has no persistence claim and publisher text is escaped',()=>{
 const manifest=syntheticBrowserManifest();manifest.methods.web.browser.network.storage_origins=[];
 manifest.operations.read.purpose='<script>synthetic-only</script>';
 manifest.methods.web.browser.network.rules.page.purpose='<img src=x onerror=syntheticOnly>';
 const html=render(manifest,'web');assert.match(html,/此方式不保存登录状态/);
 assert.doesNotMatch(html,/<script>|<img /);assert.match(html,/&lt;script&gt;/);
 assert.match(html,/&lt;img/);
});

test('readiness consent explains manual login, cancellation and group metadata',()=>{
 const manifest=syntheticBrowserManifest();
 manifest.operations.open={capability:'browser.navigate',purpose:'打开合成资产页',spec:{page:'account'}};
 manifest.operations.wait={capability:'browser.wait',purpose:'等待扫码与完整列表',spec:{page:'account',milliseconds:1000}};
 manifest.methods.web.operations.push('open','wait');
 manifest.methods.web.browser.views.assets.fields.group={selector:':scope',parent:true,attribute:'id',max_chars:50};
 const html=render(manifest,'web');
 assert.match(html,/打开网页：打开合成资产页/);assert.match(html,/等待页面就绪：等待扫码与完整列表/);
 assert.match(html,/可在读取期间取消/);assert.match(html,/自动任务登录失效时停止/);
 assert.match(html,/group：所在分组的 id/);assert.match(html,/每行 3 个字段/);
});

test('query freshness and public cache tokens are explained without exposing source response contents',()=>{
 const manifest=syntheticBrowserManifest();
 manifest.methods.web.browser.pages.account.responses=['query'];
 manifest.methods.web.browser.network.rules.query.purpose='合成资产查询 <script>external</script>';
 manifest.methods.web.browser.network.rules.static.cache_query=true;
 manifest.methods.web.browser.network.rules.query.json_content_type='application/x-www-form-urlencoded';
 const html=render(manifest,'web');
 assert.match(html,/读取前核对本次页面的数据查询已完成/);assert.match(html,/页面重载后/);
 assert.match(html,/公开资源可带十六进制版本标记及固定重试编号/);
 assert.match(html,/请求内容按严格 JSON 校验/);assert.match(html,/Content-Type 固定为/);
 assert.match(html,/合成资产查询 &lt;script&gt;external&lt;\/script&gt;/);
 assert.doesNotMatch(html,/<script>|PRIVATE-SYNTHETIC-RESPONSE/);
});

test('browser actions and retaining login each require an independent unchecked control',()=>{
 const renderControl=(component,checked)=>renderToStaticMarkup(createElement(component,{checked,onChange:()=>{}}));
 const actions=renderControl(BrowserActionConsent,false),session=renderControl(BrowserSessionOptions,false);
 for(const html of [actions,session]){
  assert.match(html,/type="checkbox"/);assert.doesNotMatch(html,/checked=""/);
 }
 assert.match(actions,/另外授权上述网页控件调用和列表滚动/);assert.match(actions,/业务副作用/);
 assert.match(session,/选填/);assert.match(session,/确认持仓时一起保存/);assert.match(session,/取消不会保存本次状态/);
 assert.match(session,/本机加密/);assert.match(session,/便携备份不包含 Cookie 或令牌/);
 assert.match(renderControl(BrowserSessionOptions,true),/checked=""/);
});

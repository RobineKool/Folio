import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server, AdapterPermissionTable, Adapters, AdapterUpdateControl, ApiNetwork, ImportSource, PlatformManager, fileSelectionError, localDataText;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({AdapterPermissionTable,Adapters,AdapterUpdateControl}=await server.ssrLoadModule('/src/Adapters.tsx'));
 ({ApiNetwork}=await server.ssrLoadModule('/src/ApiNetwork.tsx'));
 ({ImportSource}=await server.ssrLoadModule('/src/ImportSource.tsx'));
 ({PlatformManager,localDataText}=await server.ssrLoadModule('/src/PlatformManager.tsx'));
 ({fileSelectionError}=await server.ssrLoadModule('/src/FileDropZone.tsx'));
});
after(async()=>{await server?.close()});

test('permissions show host-derived capability scope, reader boundary, requirement and retention with escaped author text',()=>{
 const html=renderToStaticMarkup(createElement(AdapterPermissionTable,{permissions:[
  {data:'statement',label:'读取本次选择的本地文件',reader:'parser',purpose:'<img src=https://evil.example onerror=alert(1)>',recipient:'仅本机',required:true,required_label:'此方式必需',retention:'不保存原文'},
  {data:'stock_quote',label:'可选来源报价查询',reader:'host',purpose:'受核验报价',recipient:'GET https://broker.example/quote',required:false,required_label:'可选（受来源报价开关控制）',retention:'仅在开启来源报价时查询'}
 ]}));
 assert.match(html,/读取本次选择的本地文件/);
 assert.match(html,/可选来源报价查询/);
 assert.match(html,/可选（受来源报价开关控制）/);
 assert.match(html,/仅主程序/);
 assert.match(html,/本机解析器/);
 assert.match(html,/不保存原文/);
 assert.match(html,/&lt;img/);
 assert.doesNotMatch(html,/<img|<script|<iframe|仅加密 PDF 需要/);
});

test('new-user adapter page keeps imports uncommitted and explains first review',()=>{
 const html=renderToStaticMarkup(createElement(Adapters,{api:async()=>{},onChange:()=>{}}));
 assert.match(html,/尚未安装券商平台/);
 assert.match(html,/手动录入与场外现金仍可使用/);
 assert.match(html,/API 可直接查询预览，核对后开启计划/);
 assert.doesNotMatch(html,/确认完整持仓并保存|已启用/);
});

test('adapter importers start as dialog buttons without inline forms',()=>{
 for(const accept of ['.folio-adapter']){
  const html=renderToStaticMarkup(createElement(ImportSource,{label:'导入',fileLabel:'选择文件',urlLabel:'文件地址',accept,busy:false,onFile:async()=>{},onUrl:async()=>{},onReady:()=>{}}));
  assert.match(html,/<button[^>]*aria-haspopup="dialog"/);assert.match(html,/>导入<\/button>/);
  assert.doesNotMatch(html,/<details|<summary|<dialog|<input|<form/);
 }
});

test('drag and picker files enforce single-file type and size before inspection',()=>{
 const file=(name,size=1)=>({name,size});
 for(const accept of ['.folio-adapter']){
  assert.match(fileSelectionError([],accept,1024),/一次选择一个/);
  assert.match(fileSelectionError([file('a'),file('b')],accept,1024),/多个文件/);
  assert.match(fileSelectionError([file('private.pdf')],accept,1024),/类型不符/);
  assert.match(fileSelectionError([file('empty'+accept.split(',')[0],0)],accept,1024),/为空/);
  assert.match(fileSelectionError([file('large'+accept.split(',')[0],1025)],accept,1024),/过大/);
  assert.equal(fileSelectionError([file('valid'+accept.split(',')[0].toUpperCase(),1024)],accept,1024),'');
 }
 assert.equal(fileSelectionError([file('policy.json')],'.folio-policy,.json',1024),'');
 assert.equal(localDataText({has_data:false}),'本地无数据');
 assert.notEqual(localDataText(undefined),'本地无数据');
});

test('platform cards merge bundled and installed packages and keep retained data manageable',()=>{
 const manifest={name:'Synthetic',version:'1.0.0',author:'Example',capabilities:[]};
 const data={has_data:true,accounts:1,connections:0,credentials:0,imports:2,holdings:3,history:0};
 const installed={id:'org.folio.binance',manifest,official:true,enabled:true,versions:[],local_data:data};
 const retained={id:'dev.example.other',manifest,local_data:data};
 const empty={id:'dev.empty',manifest,local_data:{...data,has_data:false}};
 const html=renderToStaticMarkup(createElement(PlatformManager,{catalog:{bundled:[{id:installed.id,manifest}],installed:[installed],retained:[retained,empty]},api:async()=>{},busy:false,error:'',work:async()=>{},onConfigure:()=>{},onPreview:()=>{},onCleared:async()=>{},focus:null,onFocused:()=>{},message:'',permissions:()=>null,updateControl:()=>null}));
 assert.equal((html.match(/data-adapter-id=/g)||[]).length,2);
 assert.match(html,/官方适配包/);assert.match(html,/第三方适配包/);assert.match(html,/本地存在 1 个账户、2 条导入记录 数据/);
 assert.match(html,/>管理数据</);assert.match(html,/>配置账户</);assert.match(html,/>卸载</);
 assert.doesNotMatch(html,/已安装适配包|保留的本地数据|清除本平台本地数据|dev.empty/);
});

test('update controls explain local scope and disable packages without an update source',()=>{
 const render=(channel)=>renderToStaticMarkup(createElement(AdapterUpdateControl,{adapter:{id:'dev.example',manifest:{},update_channel:channel},busy:false,onCheck:()=>{}}));
 const manual=render('manual');assert.match(manual,/<button[^>]*disabled/);assert.match(manual,/导入新版文件/);assert.doesNotMatch(manual,/检查更新/);
 const bundled=render('bundled');assert.match(bundled,/检查随附版本/);assert.match(bundled,/仅检查本机/);assert.doesNotMatch(bundled,/<button[^>]*disabled/);
 const online=render('online');assert.match(online,/检查更新/);assert.doesNotMatch(online,/<button[^>]*disabled/);
});

test('shared network settings disclose proxy route and DNS recipient without requiring Binance',()=>{
 const html=renderToStaticMarkup(createElement(ApiNetwork,{api:async()=>{},onChange:()=>{},status:{mode:'system',proxy_url:'',route:'http://127.0.0.1:10808',error:''}}));
 assert.match(html,/API 与行情网络连接/);assert.match(html,/API 适配包和公开行情/);assert.doesNotMatch(html,/Bybit|币安/);assert.match(html,/127\.0\.0\.1:10808/);
 assert.match(html,/Cloudflare（cloudflare-dns\.com）/);assert.match(html,/仅发送域名和记录类型，不发送密钥、请求路径或持仓/);
 assert.match(html,/仍校验公网 IP 和服务证书/);
});


test('discovered bundled versions are actionable inside the package update control',()=>{
 const adapter={id:'org.folio.binance',official:true,update_channel:'bundled',manifest:{update_url:''}};
 const html=renderToStaticMarkup(createElement(AdapterUpdateControl,{adapter,busy:false,onCheck:()=>{},
  releases:[{digest:'synthetic-version',version:'2.4.0'}],onReview:()=>{}}));
 assert.match(html,/检查随附版本/);assert.match(html,/仅检查本机随附版本/);
 assert.match(html,/发现新版 2.4.0/);assert.match(html,/aria-label="检查更新版本 2.4.0"/);
 assert.doesNotMatch(html,/disabled|type="password"/);
});

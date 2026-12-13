import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server,MailboxConnection;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({MailboxConnection}=await server.ssrLoadModule('/src/MailboxConnection.tsx'));
});
after(async()=>{await server?.close()});
const render=config=>renderToStaticMarkup(createElement(MailboxConnection,{config,api:async()=>{throw Error('Rendering must not save or query mail')},onChange:()=>{},authentication:provider=>createElement('p',null,'AUTH:'+provider)}));

test('saved mailbox identity survives remount without rendering editable address fields',()=>{
 const config={username:'investor@example.test',host:'imap.163.com',mail_provider:'imap'};
 for(let remount=0;remount<2;remount++){
  const html=render(config);
  assert.match(html,/investor@example.test 已保存/);
  assert.match(html,/修改已保存邮箱/);assert.match(html,/IMAP · imap.163.com/);
  assert.match(html,/读取结果以首次核对为准/);assert.match(html,/AUTH:imap/);
  assert.doesNotMatch(html,/<input|<select|保存共用邮箱|邮箱有效|已连接/);
 }
});

test('unsaved mailbox requires saving its profile before showing login authorization',()=>{
 const html=render(undefined);
 assert.match(html,/type="email"/);assert.match(html,/保存共用邮箱/);
 assert.match(html,/先保存邮箱地址与收件方式/);
 assert.doesNotMatch(html,/AUTH:|已保存<|修改已保存邮箱/);
});

test('saved Microsoft mailbox exposes its own provider and escapes the address',()=>{
 const html=render({username:'synthetic+<label>@example.test',host:'imap.qq.com',mail_provider:'microsoft'});
 assert.match(html,/synthetic\+&lt;label&gt;@example.test 已保存/);
 assert.match(html,/Outlook \/ Microsoft · 授权登录/);assert.match(html,/AUTH:microsoft/);
 assert.doesNotMatch(html,/IMAP · imap.qq.com|<label>/);
});

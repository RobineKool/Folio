import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
let server,SecretCredentialField;
before(async()=>{server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});({SecretCredentialField}=await server.ssrLoadModule('/src/SecretCredentialField.tsx'))});
after(async()=>{await server?.close()});
const props={label:'PDF 密码',scope:'仅当前连接；其他连接的 PDF 密码分别保存。',saved:true,editing:false,value:'synthetic-secret-not-for-display',maxLength:200,description:'Synthetic credential',onChange:()=>{},onEdit:()=>{},onCancel:()=>{},onSave:()=>{}};
const render=changes=>renderToStaticMarkup(createElement(SecretCredentialField,{...props,...changes}));
test('saved secrets render a fixed mask and state without an input or secret value',()=>{
 for(const label of ['邮箱授权码','PDF 密码']){
  const html=render({label});assert.match(html,new RegExp(label+'已保存'));assert.match(html,/••••••••/);assert.match(html,/修改已保存的/);
  assert.doesNotMatch(html,/<input|synthetic-secret-not-for-display/);assert.match(html,/保存状态不代表读取验证通过/);
 }
 assert.equal(render({value:'longer-synthetic-draft'}),render({value:'short'}));
});
test('edit and new fields mask typed values and provide explicit save; cancel is only for an existing secret',()=>{
 const existing=render({editing:true,value:''});assert.match(existing,/type="password"/);assert.match(existing,/autocomplete="off"/i);assert.match(existing,/取消修改，沿用已保存的PDF 密码/);assert.match(existing,/保存PDF 密码/);assert.doesNotMatch(existing,/type="text"|synthetic-secret-not-for-display/);
 const fresh=render({saved:false,value:''});assert.match(fresh,/type="password"/);assert.doesNotMatch(fresh,/已保存|取消修改/);
 assert.match(render({editing:true,saveDisabled:true}),/button[^>]+disabled=""[^>]*>保存PDF 密码/);
});

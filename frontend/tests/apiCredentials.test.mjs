import {after,before,test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

let server,ApiCredentialFields;
before(async()=>{
 server=await createServer({server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 ({ApiCredentialFields}=await server.ssrLoadModule('/src/ApiCredentialFields.tsx'));
});
after(async()=>{await server?.close()});
const props={fields:['key','secret'],definitions:{key:{label:'API Key',description:'Read-only key'},secret:{label:'API Secret',description:'Matching secret'}},values:{key:'synthetic-key',secret:'synthetic-secret'},onChange:()=>{},onEdit:()=>{},onCancel:()=>{}};
const render=changes=>renderToStaticMarkup(createElement(ApiCredentialFields,{...props,...changes}));

test('saved credentials expose state and edit control without rendering password fields or values',()=>{
 const html=render({saved:true,editing:false});
 assert.match(html,/API 凭证已保存/);assert.match(html,/修改已保存的 API 凭证/);
 assert.doesNotMatch(html,/<input|synthetic-key|synthetic-secret/);
});

test('new and replacement credentials require explicit input while cancellation retains the stored pair',()=>{
 for(const saved of [false,true]){
  const html=render({saved,editing:true,values:{}});
  assert.equal((html.match(/type="password"/g)||[]).length,2);
  assert.match(html,/核对下方授权范围/);assert.match(html,/保存不会查询或导入持仓/);
  if(saved)assert.match(html,/取消修改，沿用已保存凭证/);
  assert.doesNotMatch(html,/synthetic-key|synthetic-secret/);
 }
 assert.equal(render({fields:[],saved:false,editing:false}),'');
});

test('credential save and access acknowledgement stay beside replacement fields and disappear in saved state',()=>{
 const actions={authorization:createElement('label',null,createElement('input',{type:'checkbox'}),'Review access'),
  saveControl:createElement('button',null,'保存 API 凭证')};
 const editing=render({saved:true,editing:true,...actions});
 assert.match(editing,/Matching secret[\s\S]*Review access[\s\S]*取消修改[\s\S]*保存 API 凭证/);
 const saved=render({saved:true,editing:false,...actions});
 assert.doesNotMatch(saved,/Review access|保存 API 凭证<|type="password"/);
});

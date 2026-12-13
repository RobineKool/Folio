// Local synthetic acceptance only: all API operations stay in memory.
import '../../src/style.css';
import '../../src/connections.css';
import '../../src/adapters.css';
import {useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {MailboxConnection} from '../../src/MailboxConnection';
import {ConnectorWizard} from '../../src/ConnectorWizard';
import usmart from '../../../backend/connector_v3/packages/usmart/manifest.json';
import '../../src/reload.css';

function App(){
 const stored=useRef<any>({username:'investor@example.test',host:'imap.163.com',mail_provider:'imap'});
 const [config,setConfig]=useState({...stored.current}),[mounted,setMounted]=useState(true),[editing,setEditing]=useState(false);
 const [fail,setFail]=useState(false),[wizard,setWizard]=useState(false);
 const [audit,setAudit]=useState({profileSaves:0,authSaves:0,pdfSaves:0,draftSaves:0,configures:0,previews:0,commits:0});
 const links=useRef<any[]>([]),failRef=useRef(false);failRef.current=fail;
 function count(key:keyof typeof audit){setAudit(v=>({...v,[key]:v[key]+1}))}
 async function api(path:string,body?:any):Promise<any>{
  if(path==='/mail/connection'){
   await new Promise(resolve=>setTimeout(resolve,200));
   if(failRef.current)throw Error('合成保存失败：原邮箱保留');
   stored.current={...body};count('profileSaves');return {ok:true};
  }
  if(path==='/connections')return {mail_connection:{...stored.current},credentials:{mail:{auth_code:true}}};
  if(path==='/accounts')return [{id:'synthetic-account',platform_id:usmart.id,name:'合成邮件账户',partitions:[]}];
  if(path==='/credentials/mail'){if(failRef.current)throw Error('合成凭证保存失败');count('authSaves');return {ok:true}}
  if(path.endsWith('/pdf-password')){if(failRef.current)throw Error('合成凭证保存失败');count('pdfSaves');count('draftSaves');const c={...body.configuration,id:'synthetic-mail',revision:'synthetic-password-revision',schedule:{mode:'off'},verified:false,authorized:false,credentials:{pdf_password:true}};links.current=[c];return {id:c.id,revision:c.revision}}
  if(path.endsWith('/credentials')){if(failRef.current)throw Error('合成凭证保存失败');count('pdfSaves');links.current=links.current.map(c=>({...c,credentials:{...c.credentials,pdf_password:true},revision:c.revision+'p'}));return {ok:true}}
  if(path==='/connectors/connections'&&!body)return structuredClone(links.current);
  if(path.startsWith('/connectors/connections')&&body&&!path.endsWith('/cancel')&&!path.endsWith('/preview')){
   count('configures');const c={...body,id:'synthetic-mail',revision:'synthetic-revision',schedule:{mode:'off'},verified:false,authorized:true,credentials:links.current[0]?.credentials||{}};links.current=[c];return {id:c.id,revision:c.revision};
  }
  if(path.endsWith('/cancel'))return {ok:true};
  if(path.endsWith('/preview')){count('previews');throw Error('该合成检查不读取邮件')}
  if(path==='/connectors/commit'){count('commits');throw Error('该合成检查不入账')}
  throw Error('Unexpected synthetic API path: '+path);
 }
 return <main style={{padding:24,maxWidth:1000,margin:'auto'}}>
  <h1>合成邮箱状态验收</h1>
  <p>仅 example.test 地址；无真实邮箱登录、读取或持仓。</p>
  <div className="form-actions">
   <button onClick={()=>setMounted(v=>!v)}>{mounted?'离开邮箱设置':'返回邮箱设置'}</button>
   <button onClick={()=>{stored.current={};setConfig({});setMounted(true)}}>准备空配置</button>
   <button onClick={()=>setWizard(true)}>打开邮件配置向导</button>
   <label><input type="checkbox" checked={fail} onChange={e=>setFail(e.target.checked)}/>合成保存失败</label>
  </div>
  <output data-testid="audit">{JSON.stringify({...audit,editing,stored:stored.current})}</output>
  {mounted&&<MailboxConnection config={config} api={api} onChange={()=>setConfig({...stored.current})} onEditingChange={setEditing} authentication={provider=><p>合成授权区域：{provider}（不登录）</p>}/>}
  {wizard&&<ConnectorWizard adapter={{id:usmart.id,active:'synthetic-digest',permissions:'synthetic-permissions',manifest:usmart}} initialMethod="mail" initialConnection={links.current[0]?.id||''} initialAccount="synthetic-account" api={api} onChange={()=>{}} onClose={()=>{setWizard(false);setConfig({...stored.current})}}/>}
 </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);

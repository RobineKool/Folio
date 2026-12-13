const resourceNames:Record<string,string>={document:'网页',xhr:'数据查询',fetch:'数据查询',script:'脚本',stylesheet:'样式',image:'图片',font:'字体'};

export function BrowserPermissions({definition,operations}:{definition:any;operations:any[]}){
 const browser=definition.browser,network=browser.network,rules:any[]=Object.values(network.rules);
 const origins=[...new Set(rules.map(rule=>rule.origin))];
 const views=[...new Set<string>(operations.filter(op=>op.capability==='browser.read').map(op=>op.spec.view))];
 const controls=[...new Set<string>(operations.filter(op=>op.capability.startsWith('browser.')&&op.spec.control).map(op=>op.spec.control))];
 const opening=operations.filter(op=>op.capability==='browser.navigate'),waiting=operations.filter(op=>op.capability==='browser.wait');
 const queries=[...new Set<string>(Object.values(browser.pages).flatMap((page:any)=>page.responses||[]))];
 return <section className="notice browser-policy"><div>
  <strong>{definition.label} · 浏览器访问</strong>
  <p>在独立 Edge 窗口读取声明的网页；扫码或登录由你完成。自动任务使用后台浏览器。</p>
  <p>访问网站：{origins.join('、')}</p>
  {!!opening.length&&<p>打开网页：{opening.map(op=>op.purpose).join('；')}</p>}
  {!!waiting.length&&<p>等待页面就绪：{waiting.map(op=>op.purpose).join('；')}。可在读取期间取消；自动任务登录失效时停止。</p>}
  {!!queries.length&&<p>读取前核对本次页面的数据查询已完成：{queries.map(id=>network.rules[id].purpose).join('；')}。查询失败或页面重载后，重新等待本次查询。</p>}
  <p>{network.storage_origins?.length?'登录状态仅在本机加密保存，用于此连接；适配包不能读取 Cookie 或令牌，登录状态不进入便携备份。':'此方式不保存登录状态。'}</p>
  {!!network.storage_origins?.length&&<details><summary>查看本机保存的登录状态范围</summary><p>Cookie 域：{(network.cookie_domains||[]).join('、')}<br/>浏览器存储来源：{network.storage_origins.join('、')}</p></details>}
  <details><summary>查看 {rules.length} 项网页请求范围</summary><ul className="browser-network-list">
   {rules.map((rule,i)=><li key={i}><strong>{rule.purpose}</strong>
    <p><code>{(rule.methods||['GET']).join(' / ')} {rule.origin}{rule.path}{rule.prefix?'（此路径下的公开资源）':''}</code></p>
    <p>{[...new Set<string>(rule.resources.map((resource:string)=>resourceNames[resource]||resource))].join('、')} · {rule.credentials?'使用此网站的登录状态':'不发送登录凭证'}{rule.interactive_only?' · 仅手动登录期间':''}<br/>
     {rule.frames==='child'?'仅内嵌页面':rule.frames==='any'?'主页面和内嵌页面':'仅主页面'} · 单次响应上限 {Math.round((rule.max_bytes||2097152)/1024)} KB</p>
    {!!Object.keys(rule.query||{}).length&&<p>可变查询字段：{Object.keys(rule.query).join('、')}</p>}
    {!!Object.keys(rule.body||{}).length&&<p>可变表单字段：{Object.keys(rule.body).join('、')}</p>}
    {!!Object.keys(rule.query_constants||{}).length&&<p>固定查询字段：{Object.entries(rule.query_constants).map(([name,value])=>name+'='+String(value)).join('、')}</p>}
    {rule.cache_query&&<p>公开资源可带十六进制版本标记及固定重试编号；不发送登录凭证。</p>}
    {rule.json_content_type&&<p>请求内容按严格 JSON 校验，Content-Type 固定为 <code>{rule.json_content_type}</code>。</p>}
    {!!Object.keys(rule.body_constants||{}).length&&<p>固定表单字段：{Object.entries(rule.body_constants).map(([name,value])=>name+'='+String(value)).join('、')}</p>}
   </li>)}
  </ul></details>
  {!!views.length&&<><strong>允许读取的网页内容</strong><ul>{views.map(id=>{const view=browser.views[id],purposes=operations.filter(op=>op.capability==='browser.read'&&op.spec.view===id).map(op=>op.purpose);return <li key={id}>
   {purposes.join('；')} · 最多 {view.max_rows||100} 行、每行 {Object.keys(view.fields).length} 个字段
   <details><summary>查看字段明细</summary><p>页面区域：<code>{view.root}</code></p><ul>{Object.entries(view.fields).map(([name,field]:[string,any])=><li key={name}>{name}：{field.attribute?(field.parent?'所在分组的 ':'属性 ')+field.attribute:'可见文本'} · 最多 {field.max_chars||1000} 字 · <code>{field.selector}</code></li>)}</ul></details>
  </li>})}</ul></>}
  {!!controls.length&&<><strong>允许的网页控件操作</strong><ul>{controls.map(id=>{const control=browser.controls[id],caps=operations.filter(op=>op.spec.control===id).map(op=>op.capability),actions=[caps.includes('browser.invoke')?'调用控件':null,caps.includes('browser.scroll')?'滚动指定列表':null].filter(Boolean);return <li key={id}>
   {control.label}：{actions.length?actions.join('、'):'仅识别控件'}{caps.includes('browser.scroll')?`（${control.scroll==='backward'?'向后':'向前'} 600 px）`:''}
  </li>})}</ul></>}
  <p>只读取声明的可见内容，不读取密码或可编辑输入。网页或控件变化时停止；不提供填写表单、任意脚本或文件上传。</p>
  <p>请求不跟随重定向；弹窗、下载、WebSocket 和后台 Service Worker 均阻止。服务商可能记录请求，数据及控件用途由发布者声明。</p>
 </div></section>;
}

// Read-only records retained for historical authorization review.
export function PolicyDetails({record}:{record:any}){
 const policy=record.policy;
 return <div className="policy-details">
  <p><strong>{policy.id}</strong> · 版本 {policy.version}{record.revoked?' · 已撤销':''}</p>
  <p>访问目标：{policy.origin} · 认证：{policy.auth.kind}</p>
  <p className="adapter-fingerprint">策略签发者：{record.publisher}</p>
  <p className="adapter-fingerprint">内容摘要：{record.digest}</p>
  {Object.entries(policy.scopes||{}).map(([id,value]:[string,any])=><p key={id}><strong>{value.label}</strong>：{value.description}</p>)}
  <details><summary>查询范围与只读核验依据</summary><p>{policy.read_only_basis}</p>{Object.entries(policy.operations).map(([name,op]:[string,any])=><p key={name}>{op.method} {op.path||name}<br/>{op.read_only_basis||'沿用官方核验接口策略。'}</p>)}{policy.identity&&<p>身份预检由主程序执行；完整预检响应不交给解析器。</p>}</details>
 </div>
}

export function LegacyPolicyArchive({records}:{records:any[]}){
 if(!records.length)return null;
 return <section className="panel"><div className="section-head"><div><h2>旧版接口策略记录</h2><p>仅供查看历史授权依据。旧版连接已停用；新版适配包在安装时声明访问范围，无需另装接口策略。</p></div></div><div className="connection-body"><details><summary>已保留策略（{records.length} 个版本）</summary>{records.map(record=><div key={record.digest}><PolicyDetails record={record}/><a className="text-button" href={'/api/adapters/policies/'+record.digest+'/export'} download>导出历史策略</a></div>)}</details></div></section>;
}


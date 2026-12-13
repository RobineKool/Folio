export type SoftwareCompatibilityInfo={
 historical?:boolean;
 software:string;summary:string;environment:string;required_for:string;
 verified_versions:{version:string;scope:string;verification:string}[];
 version_note:string;setup:string;independent_methods:string;
};

export function SoftwareCompatibility({value}:{value?:SoftwareCompatibilityInfo|null}){
 if(!value)return null;
 return <section className="software-compatibility" aria-label="依赖软件与兼容版本">
  <h3>{value.historical?'旧版软件兼容记录':'依赖软件与兼容版本'}</h3>
  <dl><div><dt>依赖软件</dt><dd>{value.software}</dd></div><div><dt>适用环境</dt><dd>{value.environment}</dd></div><div><dt>需要此软件的方式</dt><dd>{value.required_for}</dd></div></dl>
  {value.verified_versions.length>0&&<div className="table-wrap"><table><thead><tr><th>客户端版本</th><th>适用范围</th><th>验证记录</th></tr></thead><tbody>{value.verified_versions.map(row=><tr key={row.version}><td>{row.version}</td><td>{row.scope}</td><td>{row.verification}</td></tr>)}</tbody></table></div>}
  <p>{value.version_note}</p><p>{value.setup}</p><p>{value.independent_methods}</p>
  <p className="help">{value.historical?'此记录仅描述旧版内置读取器，当前版本不再运行它。升级后请核对新版适配包声明的软件要求与访问范围。':'软件要求由适配包声明。升级后请按新版说明重新核对软件版本、页面和访问范围。'}</p>
 </section>;
}

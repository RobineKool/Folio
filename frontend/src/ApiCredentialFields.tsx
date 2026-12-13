import {LockKeyhole} from 'lucide-react';
import type {ReactNode} from 'react';

type Props={fields:string[];definitions:Record<string,{label:string;description:string}>;values:Record<string,string>;saved:boolean;editing:boolean;onChange:(id:string,value:string)=>void;onEdit:()=>void;onCancel:()=>void;authorization?:ReactNode;saveControl?:ReactNode};
export function ApiCredentialFields({fields,definitions,values,saved,editing,onChange,onEdit,onCancel,authorization,saveControl}:Props){
 if(!fields.length)return null;
 return <section className="api-credentials" aria-label="API 凭证">
  {saved&&!editing?<div className="api-credentials-saved">
   <LockKeyhole size={24} aria-hidden="true"/><strong>API 凭证已保存</strong>
   <p>本机加密保存，继续配置时直接沿用。已保存的原值不会回显。</p>
   <button className="secondary" onClick={onEdit}>修改已保存的 API 凭证</button>
  </div>:<>
   {saved&&<p className="help">正在修改凭证。保存后替换原凭证；取消修改会继续使用原凭证。</p>}
   {fields.map(id=><label className="field" key={id}>{definitions[id].label}（必填）<input type="password" autoComplete="off" spellCheck={false} value={values[id]||''} maxLength={2000} onChange={e=>onChange(id,e.target.value)}/><small>{definitions[id].description}</small></label>)}
   <p className="help">请完整填写凭证并核对下方授权范围，再点击“保存 API 凭证”。保存不会查询或导入持仓。</p>
   {authorization}
   <div className="api-credentials-actions">{saved&&<button className="secondary" onClick={onCancel}>取消修改，沿用已保存凭证</button>}{saveControl}</div>
  </>}
 </section>;
}

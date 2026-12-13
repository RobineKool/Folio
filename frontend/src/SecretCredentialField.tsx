import {useEffect,useRef} from 'react';
import {LockKeyhole} from 'lucide-react';
import './secret-credential.css';

type Props={label:string;scope:string;saved:boolean;editing:boolean;value:string;maxLength:number;description:string;disabled?:boolean;saveDisabled?:boolean;onChange:(value:string)=>void;onEdit:()=>void;onCancel:()=>void;onSave:()=>void};
export function SecretCredentialField({label,scope,saved,editing,value,maxLength,description,disabled=false,saveDisabled=false,onChange,onEdit,onCancel,onSave}:Props){
 const input=useRef<HTMLInputElement>(null);
 useEffect(()=>{if(editing)input.current?.focus()},[editing]);
 return <section className="secret-credential" aria-label={label}>
  <p className="help secret-credential-scope">{scope}</p>
  {saved&&!editing?<div className="secret-credential-saved">
   <LockKeyhole size={24} aria-hidden="true"/><strong role="status">{label}已保存</strong>
   <span className="secret-credential-mask" aria-hidden="true">••••••••</span>
   <p>本机加密保存，继续配置时沿用。原值不会回显；保存状态不代表读取验证通过。</p>
   <button className="secondary" disabled={disabled} onClick={onEdit}>修改已保存的{label}</button>
  </div>:<>
   {saved&&<p className="help">正在修改{label}；保存后替换，取消继续沿用原值。</p>}
   <label className="field">{label}<input ref={input} type="password" autoComplete="off" spellCheck={false} maxLength={maxLength} value={value} disabled={disabled} onChange={e=>onChange(e.target.value)}/><small>{description}</small></label>
   <div className="secret-credential-actions">{saved&&<button className="secondary" disabled={disabled} onClick={onCancel}>取消修改，沿用已保存的{label}</button>}<button className="secondary" disabled={disabled||saveDisabled||!value} onClick={onSave}>保存{label}</button></div>
  </>}
 </section>;
}

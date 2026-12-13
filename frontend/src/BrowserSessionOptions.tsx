export function BrowserSessionOptions({checked,onChange}:{checked:boolean;onChange:(value:boolean)=>void}){
 return <label className="checkbox"><input type="checkbox" checked={checked} onChange={e=>onChange(e.target.checked)}/><span>保存此连接的登录状态，供下次读取使用（选填）<small className="help">仅在本机加密保存；确认持仓时一起保存，取消不会保存本次状态。适配包和便携备份不包含 Cookie 或令牌。</small></span></label>;
}

export function BrowserActionConsent({checked,onChange}:{checked:boolean;onChange:(value:boolean)=>void}){
 return <label className="checkbox"><input type="checkbox" checked={checked} onChange={e=>onChange(e.target.checked)}/>我另外授权上述网页控件调用和列表滚动。请核对每项用途；发布者声明不能保证按钮没有业务副作用。</label>;
}

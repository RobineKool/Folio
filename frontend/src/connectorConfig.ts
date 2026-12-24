export function automaticSource(kind:string){return !['file','desktop'].includes(kind)}

export function connectionStartStep(connection:any,requested:number){
 if(!connection||requested<=0)return 0;
 if(requested===2||!connection.authorized||connection.ready===false||connection.executable===false||connection.kind==='file')return 2;
 return requested===4&&connection.verified?4:3;
}

export function matchingConnections(links:any[],adapter:string,account:string,method:string,scopes:string[]){
 return links.filter(c=>c.adapter_id===adapter&&c.account_id===account&&c.method===method&&c.scopes.some((s:string)=>scopes.includes(s)));
}

export function configurationAccounts(accounts:any[],adapter:string){
 return accounts.filter(account=>account.platform_id===adapter);
}
export function configurationAccount(accounts:any[],selected:string){
 return accounts.some(a=>a.id===selected)?selected:'';
}

export function defaults(fields:Record<string,any>){
 return Object.fromEntries(Object.entries(fields).filter(([,f])=>f.default!==null&&f.default!==undefined).map(([key,f])=>[key,f.default]));
}
export function configIssue(fields:Record<string,any>,values:Record<string,any>){
 for(const [key,f] of Object.entries(fields)){
  const value=values[key]??f.default;
  if(value===null||value===undefined){if(f.required)return f.label+'为必填项。';continue}
  if(f.type==='integer'&&(!Number.isInteger(value)||value<f.minimum||value>f.maximum))return f.label+'需要填写范围内的整数。';
  if((f.type==='string'||f.type==='choice')&&(typeof value!=='string'||value.length>f.max_length||(f.required&&!value.trim())))return '请检查'+f.label+'。';
  if(f.type==='choice'&&!f.choices.includes(value))return '请选择'+f.label+'。';
 }
 return '';
}
export function fileAccept(manifest:any,method:string){
 const formats=manifest.methods[method].operations.map((id:string)=>manifest.operations[id]).filter((o:any)=>o.capability==='file.read_text').map((o:any)=>o.spec.format);
 return [...new Set(formats.flatMap((f:string)=>f==='pdf'?['.pdf']:f==='csv'?['.csv']:['.json','.txt']))].join(',');
}

export function selectedOperations(manifest:any,method?:string,scopes?:string[]):string[]{
 if(!method)return Object.keys(manifest.operations);
 const selected=manifest.methods[method],proof=selected.proof;
 if(!scopes||proof?.kind!=='http_portfolio')return selected.operations;
 const needed=new Set<string>([proof.identity_operation]);
 for(const name of scopes){
  const scope=proof.scopes[name];
  if(!scope)continue;
  for(const id of scope.evidence)needed.add(id);
  const quote=scope.quote||scope.positions?.quote;
  if(quote)needed.add(quote.operation);
 }
 return selected.operations.filter((id:string)=>{
  const op=manifest.operations[id];
  return needed.has(id)||op.capability.startsWith('checkpoint.')||
    (op.capability==='portfolio.baseline.read'&&scopes.includes(op.spec.scope));
 });
}

export function credentialFields(manifest:any,method:string,scopes?:string[]):string[]{
 return [...new Set<string>(selectedOperations(manifest,method,scopes).flatMap((id:string)=>{
  const op=manifest.operations[id];
  return op.capability==='http.request'?[op.spec.auth?.key,op.spec.auth?.secret].filter((s:any)=>typeof s==='string'):[];
 }))];
}

export function defaultScopes(method:any):string[]{
 return method.default_scopes?.length?method.default_scopes:method.scopes;
}
export function offeredMethods(manifest:any):Array<[string,any]>{
 return Object.entries(manifest.methods);
}
export function startingMethod(manifest:any,requested?:string):string{
 const available=offeredMethods(manifest);
 return available.some(([id])=>id===requested)?requested!:available[0][0];
}
export function scopeIssue(method:any,scopes:string[]){
 const pooled:string[]=method.proof?.activity?.scopes||[];
 return pooled.some(scope=>scopes.includes(scope))&&!pooled.every(scope=>scopes.includes(scope))?'流水与合并成本核对需要同时选择全部关联范围。':'';
}
export function completionSchedule(connection:any,canSchedule:boolean,restorePlan:boolean,frequency:string){
 canSchedule=canSchedule&&automaticSource(connection.kind);
 // A disabled schedule picker cannot consent to discarding a pending plan.
 // Reauthorization leaves updated connections in manual mode.
 if(!canSchedule&&connection.schedule?.mode==='off')return null;
 if(canSchedule&&restorePlan&&connection.pending_schedule)return connection.pending_schedule;
 return {mode:!canSchedule||frequency==='off'?'off':'interval',minutes:frequency==='off'?30:Number(frequency),
  times:['09:00'],timezone:'Asia/Hong_Kong',catch_up:true};
}

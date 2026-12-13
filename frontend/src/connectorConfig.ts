export function automaticSource(kind:string){return !['file','desktop'].includes(kind)}

export function connectionStartStep(connection:any,requested:number){
 if(!connection||requested<=0)return 0;
 if(requested===2||!connection.authorized||connection.kind==='file')return 2;
 return requested===4&&connection.verified?4:3;
}

export function matchingConnections(links:any[],adapter:string,account:string,method:string,scopes:string[]){
 return links.filter(c=>c.adapter_id===adapter&&c.account_id===account&&c.method===method&&c.scopes.some((s:string)=>scopes.includes(s)));
}

export function configurationAccounts(accounts:any[],adapter:string){
 return accounts.filter(account=>account.platform_id===adapter&&!account.connector_account_alias&&!account.connector_migration_targets?.length);
}
export function configurationAccount(accounts:any[],selected:string){
 const account=accounts.find(account=>account.id===selected);
 return account?.connector_migration_targets?.length?'':account?.connector_account_alias||selected;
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

export function credentialFields(manifest:any,method:string):string[]{
 return [...new Set<string>(manifest.methods[method].operations.flatMap((id:string)=>{
  const op=manifest.operations[id];
  return op.capability==='http.request'?[op.spec.auth?.key,op.spec.auth?.secret].filter((s:any)=>typeof s==='string'):[];
 }))];
}

export function defaultScopes(method:any):string[]{
 return method.default_scopes?.length?method.default_scopes:method.scopes;
}
// Product rollout: defer creating advanced API reconstruction/cost flows.
// Use signed method semantics, never a platform ID or translated method label.
// Existing connections and the underlying protocol remain available unchanged.
export function deferredApiMethod(method:any):boolean{
 return method.kind==='api'&&!!(method.baseline||method.proof?.activity?.costs);
}
export function offeredMethods(manifest:any,retained?:string):Array<[string,any]>{
 return Object.entries(manifest.methods).filter(([id,definition])=>id===retained||!deferredApiMethod(definition));
}
export function startingMethod(manifest:any,requested?:string):string{
 const available=offeredMethods(manifest);
 return available.some(([id])=>id===requested)?requested!:available[0]?.[0]||Object.keys(manifest.methods)[0];
}
export function scopeIssue(method:any,scopes:string[]){
 const pooled:string[]=method.proof?.activity?.scopes||[];
 return pooled.some(scope=>scopes.includes(scope))&&!pooled.every(scope=>scopes.includes(scope))?'流水与合并成本核对需要同时选择全部关联范围。':'';
}
export function completionSchedule(connection:any,canSchedule:boolean,restorePlan:boolean,frequency:string){
 canSchedule=canSchedule&&automaticSource(connection.kind);
 // A disabled schedule picker cannot consent to discarding a pending plan.
 // Reauthorization leaves migrated/updated connections in manual mode.
 if(!canSchedule&&connection.schedule?.mode==='off')return null;
 if(canSchedule&&restorePlan&&connection.pending_schedule)return connection.pending_schedule;
 return {mode:!canSchedule||frequency==='off'?'off':'interval',minutes:frequency==='off'?30:Number(frequency),
  times:['09:00'],timezone:'Asia/Hong_Kong',catch_up:true};
}

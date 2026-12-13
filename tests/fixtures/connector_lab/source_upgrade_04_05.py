"""Normal synthetic upgrade via two unmodified application source stages.

This does not install either program, run a VM, or use the user's data.
"""
from pathlib import Path
import argparse, copy, hashlib, json, os, shutil, subprocess, sys, time
from decimal import Decimal

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--repo',required=True,type=Path,help='Repository with the verified 0.4 and AC 0.5 build stages')
parser.add_argument('--output',required=True,type=Path,help='New directory for synthetic vaults and reports; must not exist')
parser.add_argument('--phase',choices=('old','new','rollback'),help=argparse.SUPPRESS)
args=parser.parse_args()
ROOT=args.repo.resolve(strict=True)
OUT=args.output.absolute()
OLD=ROOT/'tmp/release-0.4.0-20261018/build-final/stage-final'
NEW=ROOT/'tmp/connector-05-account-controls-bundle-20261029/stage'
COMMIT04='785b5926f43424662b1f4d583d6135341dd4e991'
COMMIT05='a6009bd01cf4a9f4646539c27acd6848f966e390'
KINDS=('account','snapshot','current','override','pnl_override','override_history','tag_catalog')
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def inventory(root):
 return {p.relative_to(root).as_posix():sha(p) for p in root.rglob('*')
         if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc'}

def phase(name):
 stage=NEW if name=='new' else OLD
 directory=OUT/('upgraded-copy' if name=='new' else 'compatibility-copy' if name=='rollback' else 'original-04')
 os.chdir(stage);sys.path.insert(0,str(stage));sys.dont_write_bytecode=True
 from backend.app import create_app
 from backend.vault import Vault
 from backend.adapters.schema import APP_VERSION
 from fastapi.testclient import TestClient
 import backend.app
 assert Path(backend.app.__file__).resolve().is_relative_to(stage)
 assert APP_VERSION==('0.5.0' if name=='new' else '0.4.0')
 v=Vault(directory)
 checks=[]
 def checked(case,condition):
  assert condition,case
  checks.append({'case':case,'passed':True})
  save(OUT/(name+'-progress.json'),{'state':'running','checks':checks})
  print(json.dumps({'phase':name,'passed':case}),flush=True)
 def finances():return {kind:sorted(copy.deepcopy(v.all(kind)),key=lambda x:json.dumps(x,sort_keys=True)) for kind in KINDS}
 if name=='old':
  # Only the two documented background plans are disabled, on a new synthetic vault.
  v.put('settings','market',{'schedule':{'mode':'off'}})
  v.put('config','fx',{'schedule':{'mode':'off'}})
 app=create_app(v,run_scheduler=False)
 try:
  with TestClient(app) as client:
   client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
   def get(path):
    response=client.get(path);assert response.status_code==200,(path,response.status_code)
    return response.json()
   def post(path,**kw):
    response=client.post(path,**kw);assert response.status_code==200,(path,response.status_code,response.text[:240])
    return response.json()
   def row():
    rows=get('/api/dashboard?base=USD')['holdings']
    assert len(rows)==1
    return rows[0]
   def csv(file,at,account_id=None):
    data={'source':'manual','account':'F-CSV-Upgrade','as_of':at}
    if account_id:data.update(account_id=account_id,partition_id='holdings')
    with (ROOT/'outputs/Folio-0.5.0-F-common-bridge-20261028/inputs'/file).open('rb') as f:
     return post('/api/import/csv',data=data,files={'file':(file,f,'text/csv')})
   if name=='old':
    checked('original 0.4 starts with no accounts or holdings',get('/api/accounts')==[] and get('/api/dashboard')['holdings']==[])
    p=csv('01-valid.csv','2026-09-01T09:00:00+08:00')
    checked('0.4 first CSV preview does not write holdings',not v.all('snapshot'))
    post('/api/import/commit/'+p['preview_id']);first=row();account=get('/api/accounts')[0]['id']
    checked('0.4 first source creates 2 shares and 200 USD',Decimal(first['quantity'])==2 and Decimal(first['value'])==200)
    p=csv('05-newer.csv','2026-09-02T09:00:00+08:00',account)
    checked('0.4 second preview leaves first current holding',Decimal(row()['quantity'])==2)
    post('/api/import/commit/'+p['preview_id']);h=row()
    checked('0.4 two histories have 3 current shares and 300 USD',len(v.all('snapshot'))==2 and Decimal(h['quantity'])==3 and Decimal(h['value'])==300)
    post('/api/holdings/'+h['id'],json={'snapshot_id':h['snapshot_id'],'category':'stock','risk':'medium',
         'risk_mode':'manual','cost':'120','cost_mode':'total','cost_action':'set'})
    cat=get('/api/tags')
    cat=post('/api/tags',json={'version':cat['version'],'action':'create_group','name':'F synthetic group','color':'blue'})
    group=cat['groups'][0]['id']
    cat=post('/api/tags',json={'version':cat['version'],'action':'create_tag','group_id':group,'name':'F synthetic bookmark'})
    tag=cat['groups'][0]['tags'][0]['id']
    post('/api/holdings/'+h['id']+'/tags',json={'version':cat['version'],'tag_ids':[tag]})
    h=row()
    checked('0.4 manual cost risk and tag are applied through API',Decimal(h['cost'])==120 and Decimal(h['pnl_amount'])==180 and h['risk']=='medium' and len(h['custom_tags'])==1)
    baseline={'version':APP_VERSION,'financial_records':finances(),'account':get('/api/accounts')[0],
              'holding':h,'history':get('/api/imports'),
              'market':get('/api/market'),'connections':get('/api/connections')}
    save(OUT/'baseline-04.json',baseline)
   else:
    baseline=json.loads((OUT/'baseline-04.json').read_text(encoding='utf-8'))
    checked(name+' opening preserves exact account snapshot current and manual records',finances()==baseline['financial_records'])
    h=row();original=baseline['holding']
    fields=('id','snapshot_id','symbol','quantity','price','value','cost','pnl_amount','risk','risk_mode','custom_tags')
    checked(name+' opening preserves exact identity financial and user-visible fields',all(h.get(k)==original.get(k) for k in fields))
    checked(name+' keeps both historical IDs and absolute source times',
      {(s['id'],s['account_id'],s['partition_id'],s['as_of']) for s in v.all('snapshot')}==
      {(s['id'],s['account_id'],s['partition_id'],s['as_of']) for s in baseline['financial_records']['snapshot']})
    checked(name+' market and reference plans stay off',get('/api/market')['settings']['schedule']['mode']=='off' and
      all(j['config']['schedule']['mode']=='off' for j in get('/api/connections')['jobs']))
    if name=='new':
     account=baseline['account']['id']
     checked('0.5 account ID platform and partitions remain exact',
       all(get('/api/accounts')[0].get(k)==baseline['account'].get(k) for k in ('id','platform_id','partitions')))
     before=finances();p=csv('05-newer.csv','2026-09-02T09:00:00+08:00',account)
     checked('0.5 same-account CSV preview retains old finances exactly',finances()==before)
     # Dismissing the manual CSV preview has no POST side effect; do not commit this token.
     checked('0.5 discarded preview retains original current and history',finances()==before and row()['id']==original['id'])
     p=csv('05-newer.csv','2026-09-02T09:00:00+08:00',account)
     post('/api/import/commit/'+p['preview_id']);h=row()
     checked('0.5 repeated same-time source retains account and holding IDs',h['id']==original['id'] and get('/api/accounts')[0]['id']==account)
     checked('0.5 repeated same-time source retains 3 shares 300 USD and manual cost',Decimal(h['quantity'])==3 and Decimal(h['value'])==300 and Decimal(h['cost'])==120 and Decimal(h['pnl_amount'])==180)
     checked('0.5 repeated same-time source retains risk and tag',h['risk']=='medium' and h['custom_tags']==original['custom_tags'])
     checked('0.5 repeat preserves both original snapshot IDs',
       {s['id'] for s in baseline['financial_records']['snapshot']} <= {s['id'] for s in v.all('snapshot')})
     checked('0.5 no source credentials or connector plans created',not v.all('secret') and not v.all('connector_connection'))
    save(OUT/(name+'-state.json'),{'version':APP_VERSION,'account':get('/api/accounts')[0],
      'holding':row(),'history':get('/api/imports'),'financial_records':finances()})
   checked(name+' uses real Windows DPAPI and no source credentials',(directory/'key.dpapi').is_file() and not v.all('secret'))
 finally:
  v.db.close()
 result={'phase':name,'source_version':APP_VERSION,'passed':len(checks),'checks':checks,
         'source_stage':str(stage),'actual_source_API_and_encrypted_vault':True,'installed_executable_or_VM':False}
 save(OUT/(name+'-result.json'),result)
 save(OUT/(name+'-progress.json'),{'state':'finished','checks':checks})

def controller():
 assert not OUT.exists();OUT.mkdir()
 start=time.monotonic();before={'old':inventory(OLD),'new':inventory(NEW)}
 # Old source is matched to the original release commit, not simulated by changing APP_VERSION.
 old_names=subprocess.check_output(['git','ls-tree','-r','--name-only',COMMIT04,'--','backend'],cwd=ROOT,text=True).splitlines()
 excluded=[rel for rel in old_names if not (OLD/rel).is_file()]
 assert all(rel.startswith(('backend/adapters/examples/','backend/adapters/official-src/','backend/adapters/sdk/')) for rel in excluded)
 old_names=[rel for rel in old_names if (OLD/rel).is_file()]
 for rel in old_names:
  expected=subprocess.check_output(['git','show',COMMIT04+':'+rel],cwd=ROOT)
  assert (OLD/rel).read_bytes().replace(b'\r\n',b'\n')==expected.replace(b'\r\n',b'\n'),rel
 context=json.loads((ROOT/'tmp/connector-05-account-controls-bundle-20261029/build-context.json').read_text(encoding='utf-8'))
 assert context['source_commit']==COMMIT05
 staged=json.loads((ROOT/'tmp/connector-05-account-controls-bundle-20261029/staging-inventory.json').read_text(encoding='utf-8'))
 assert before['new']==staged
 save(OUT/'source-stage-inventories-before.json',before)
 environment=os.environ.copy();environment['PYTHONDONTWRITEBYTECODE']='1';environment['PYTHONUTF8']='1'
 processes=[]
 for name in ('old','new','rollback'):
  if name=='new':
   for folder in ('upgraded-copy','compatibility-copy'):
    shutil.copytree(OUT/'original-04',OUT/folder)
  t=time.monotonic()
  with (OUT/(name+'.log')).open('wb') as log:
   p=subprocess.Popen([sys.executable,'-B','-X','utf8',str(Path(__file__).resolve()),'--repo',str(ROOT),'--output',str(OUT),'--phase',name],
     cwd=ROOT,env=environment,stdout=log,stderr=subprocess.STDOUT)
   save(OUT/'process.json',{'state':'running','phase':name,'pid':p.pid,'completed':processes})
   code=p.wait()
  item={'phase':name,'exit_code':code,'seconds':time.monotonic()-t,'log_sha256':sha(OUT/(name+'.log'))}
  processes.append(item);print(json.dumps(item),flush=True)
  if code:
   save(OUT/'process.json',{'state':'terminal','exit_code':code,'processes':processes})
   raise SystemExit(code)
 after={'old':inventory(OLD),'new':inventory(NEW)}
 assert after==before
 # Rollback only opens the preserved pre-upgrade copy; it never opens the upgraded database.
 results=[json.loads((OUT/(name+'-result.json')).read_text(encoding='utf-8')) for name in ('old','new','rollback')]
 result={'date':'2026-10-29','scope':'Normal source-stage CSV upgrade and untouched compatible-copy reopen, not installer/VM/F acceptance',
  'old_source_commit':COMMIT04,'current_source_commit':COMMIT05,'checks':results,
  'passed':sum(item['passed'] for item in results),'old_tracked_backend_files_git_matched':len(old_names),
  'old_build_excluded_developer_examples_and_Rust_sources':len(excluded),
  'current_stage_matches_built_candidate':True,'stages_unchanged_before_after':True,
  'processes':processes,'seconds':time.monotonic()-start,
  'real_credentials_used':False,'private_vault_used':False,'test_key_or_monkeypatch_used':False,
  'scheduler_started':False,'listener_started':False,'network_browser_desktop_VM_used':False,
  'old_application_opened_upgraded_database':False,'full_F_or_G8_closed':False}
 save(OUT/'result.json',result)
 save(OUT/'process.json',{'state':'terminal','exit_code':0,'processes':processes,'seconds':time.monotonic()-start})
 print(json.dumps({'passed':result['passed'],'stages_unchanged':True,'scope':result['scope']}),flush=True)

if __name__=='__main__':
 if args.phase:phase(args.phase)
 else:controller()

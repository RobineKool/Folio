"""Rebuild static declarations from the frozen legacy baseline (development only).

This script is never imported by the host or the connector. Platform semantics
end up inside the signed manifest and compiled Wasm, with no policy dependency.
"""
from pathlib import Path
import json
import sys
from urllib.parse import parse_qs

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT))
from backend.connector_v3.http import HttpSpec
from backend.connector_v3.http_evidence import HttpPortfolioProof
from backend.connector_v3.schema import Manifest
from backend.connector_v3.http import project
from backend.connector_v3.schema import Result
from backend.adapters.package import canonical,digest

HERE=Path(__file__).resolve().parent


def build():
    old=json.loads((ROOT/'backend/adapters/examples/bybit-accounts/policy-request.json').read_text(encoding='utf-8'))
    operations={};rules={}
    auth={'kind':'hmac_sha256','key':'api_key','secret':'api_secret','key_header':'X-BAPI-API-KEY',
        'signature_header':'X-BAPI-SIGN','timestamp_header':'X-BAPI-TIMESTAMP',
        'clock_recovery':{'error':'retCode','equals':10002,'server_time':'time'},
        'parts':[{'source':'timestamp'},{'source':'key'},{'source':'literal','value':'20000'},{'source':'query'}]}
    for name,op in old['operations'].items():
        fields={};row_fields={}
        def alias(path,*,row=False,kind='scalar',preferred=None):
            target=row_fields if row else fields
            for key,field in target.items():
                if field['path']==path and field.get('kind','scalar')==kind:return key
            key=preferred or 'f'+str(len(target))
            if key in target:raise ValueError('Alias collision')
            target[key]={'path':path,**({'kind':kind} if kind!='scalar' else {})}
            return key
        for key,path in op.get('fields',{}).items():alias(path,row=True,preferred=key)
        for key,path in op.get('metadata',{}).items():alias(path,preferred=key)
        def condition(c,*,row=False):
            result={'field':alias(c['path'],row=row,kind='length' if c['kind']=='length' else 'scalar'),
                'kind':'one_of' if c['kind']=='length' else c['kind']}
            if c['kind']=='length':result['values']=[c['length']]
            if 'values' in c:result['values']=c['values']
            if 'other' in c:result['other']=alias(c['other'],row=row)
            if c.get('when'):result.update(when_operation=c['when']['operation'],when_field=c['when']['path'],when_values=c['when']['values'])
            return result
        checks=[{'field':alias(c['path']), 'kind':'one_of','values':[c['equals']]} for c in op['checks']]
        checks += [condition(c) for c in op.get('guards',[])]
        row_checks=[]
        for guard in op.get('row_guards',[]):
            if name=='unified' and guard['path']=='accruedInterest':
                # Isolated wallets can omit the interest amount as an empty string.
                # Both borrowing fields and all position/equity checks still apply to every coin.
                for mode,kind in [('REGULAR_MARGIN','zero'),('ISOLATED_MARGIN','zero_or_empty')]:
                    row_checks.append(condition({**guard,'kind':kind,
                        'when':{'operation':'account','path':'mode','values':[mode]}},row=True))
            else:
                row_checks.append(condition(guard,row=True))
        rule={'checks':checks,'row_checks':row_checks}
        if name=='unified':
            rule['variable_fields']=[alias('result.list.0.totalEquity'),alias('result.list.0.totalWalletBalance')]
        if op.get('rows'):rule['rows']='items'
        if op.get('subject_path'):rule['subject']=alias(op['subject_path'])
        if op.get('pagination'):
            page=op['pagination']
            rule.update(cursor_field=alias(page['next'],preferred='cursor'),cursor_argument='cursor',max_pages=page['max_pages'])
        if name=='identity':
            identity_field=alias(old['identity']['subject'],preferred='uid')
            checks.append({'field':alias(old['identity']['read_only']['path'],preferred='read_only'),'kind':'one_of','values':[1]})
            identity_checks=checks
        else:rules[name]=rule
        if row_fields:
            for candidate in ('position','product','symbol','coin'):
                if candidate in row_fields:
                    rule['unique']=[candidate];break
        raw_spec={'origin':old['origin'],'path':op['path'],'constants':op.get('constants',{}),
            'headers':{} if op.get('public') else {'X-BAPI-RECV-WINDOW':'20000'},
            'auth':{'kind':'none'} if op.get('public') else auth,'fields':fields,
            'rows':{'items':{'path':op['rows'],'fields':row_fields,'max_rows':op.get('max_rows',1000)}} if op.get('rows') else {}}
        parameters={}
        if op.get('pagination'):
            raw_spec['parameters']={'cursor':'cursor'}
            parameters={'cursor':{'label':'分页游标','default':'','max_length':500}}
        operations[name]={'capability':'http.request','purpose':op['read_only_basis'],
            'spec':HttpSpec.model_validate(raw_spec).model_dump(mode='json'),'parameters':parameters}
    scopes={}
    for name,scope in old['scopes'].items():
        rule={k:scope[k] for k in ('operation','evidence','symbol','quantity','market','unknown_market','category','assets')}
        rule.update(unique=scope.get('unique',[scope['symbol']]),aggregate=scope.get('aggregate',False),warnings=scope.get('warnings',[]))
        if scope.get('catalog'):
            catalog=scope['catalog'];rule['catalog']={k:catalog[k] for k in ('operation','key','row_key','symbol')}
            rule['catalog']['checks']=[{'field':c['path'],'kind':c['kind'],'values':c['values']} for c in catalog['guards']]
        scopes[name]=rule
    proof=HttpPortfolioProof.model_validate({'kind':'http_portfolio','identity_operation':'identity','identity_field':identity_field,
        'identity_checks':identity_checks,'operations':rules,'scopes':scopes}).model_dump(mode='json')
    manifest=Manifest.model_validate({'id':'org.folio.bybit.accounts','name':'Bybit 国际版 · 可选账户','author':'持仓簿',
        'description':'读取 Bybit 国际版资金钱包、受限统一账户现货、活期理财和非 LST 链上质押本金。',
        'license':'MIT','version':'2.0.4','min_app':'0.5.2','required_host_capabilities':['workflow.v1','http.v1','http.request','http.variable_fields.v1','http.conditional_empty.v1','auth.hmac_sha256.v1','auth.clock.v1'],
        'credentials':{'api_key':{'label':'API Key','description':'自己账户的系统生成 HMAC、Read-Only API Key。'},
            'api_secret':{'label':'API Secret','description':'与此 Key 配对的 Secret，仅由本机宿主用于上述已授权接口签名。'}},
        'scopes':{n:{'label':s['label'],'description':s['description'],'kind':'quantity'} for n,s in old['scopes'].items()},
        'methods':{'api':{'label':'只读 API','kind':'api','scopes':list(scopes),'default_scopes':['fund'],'operations':list(operations),
            'progress':{'identity':'核对只读权限与账户身份','reading':'读取并重复核对所选资产范围'},'proof':proof}},
        'operations':operations,'tests':['tests/fund.json','tests/all.json','tests/empty.json','tests/identity-rejected.json','tests/isolated-empty-interest.json'],
        'changes':'兼容逐仓纯现货钱包中个别币种应计利息返回空字符串的情况。两轮都核验逐币种借款、权益、保证金和全部合约仓位。需要 Folio 0.5.2 RC.4 或支持此项核验的后续版本。'})
    return manifest,proof


def main():
    manifest,proof=build()
    for name,value in [('manifest.json',manifest.model_dump(mode='json')),('proof.json',proof)]:
        (HERE/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\r\n')
    raw=json.loads((ROOT/'backend/adapters/examples/bybit-accounts/mock-responses.json').read_text(encoding='utf-8'))['requests']
    values={}
    for name,op in manifest.operations.items():
        matches=[r for r in raw if r['path']==op.spec['path'] and
            parse_qs(r['query'])=={k:[str(v)] for k,v in op.spec['constants'].items()}]
        if not matches or any(r['response']!=matches[0]['response'] for r in matches):raise ValueError('Ambiguous frozen raw response')
        values[name]=matches[0]['response']
    # Expected balances are fixed legacy-baseline facts, not reconstructed by
    # the new verifier or Wasm implementation under test.
    balances={'fund':('USDT','100'),'unified':('BTC','0.2'),'earn_flexible':('USDT','250'),'earn_onchain':('ETH','1.2')}
    for name,selected in [('fund',['fund']),('all',list(proof['scopes'])),('empty',['fund']),('identity-rejected',['fund']),
                          ('isolated-empty-interest',['unified'])]:
        names=sorted({n for s in selected for n in proof['scopes'][s]['evidence']})
        sequence=['identity',*names,*names,'identity']
        if name=='identity-rejected':sequence=['identity']
        transcript=[];refs={}
        for op_name in sequence:
            op=manifest.operations[op_name]
            spec=HttpSpec.model_validate(op.spec)
            response=json.loads(json.dumps(values[op_name]))
            if name=='empty' and op_name=='fund':response['result']['balance']=[]
            if name=='identity-rejected':response['result']['readOnly']=0
            if name=='isolated-empty-interest' and op_name=='account':
                response['result']['marginMode']='ISOLATED_MARGIN'
            if name=='isolated-empty-interest' and op_name=='unified':
                wallet=response['result']['list'][0]
                wallet.update(totalInitialMargin='',totalMaintenanceMargin='')
                wallet['coin'][0]['accruedInterest']=''
            args={'cursor':''} if spec.parameters else {}
            transcript.append({'request':{'capability':'http.request','spec':op.spec,'arguments':args},
                'response':{'data':{'response':project(response,spec),'response_hash':digest(canonical(response))},'complete':False,'empty':False}})
            refs.setdefault(op_name,[]).append('r'+str(len(transcript)))
        fixture={'context':{'connection_id':'synthetic-api','account_id':'synthetic-account','method':'api','scopes':selected},'transcript':transcript}
        if name=='identity-rejected':fixture['error']='INCOMPLETE'
        else:
            batches=[]
            for scope in selected:
                symbol,quantity=balances[scope]
                evidence=[refs[n][-1] for n in proof['scopes'][scope]['evidence']]
                holdings=[] if name=='empty' else [{'market':'crypto','symbol':symbol,'name':symbol,'category':'crypto','currency':'USD','quantity':quantity}]
                batches.append({'scope':scope,'kind':'quantity','as_of':'2026-01-01T00:00:00Z','timestamp_kind':'retrieved',
                    'holdings':holdings,'warnings':proof['scopes'][scope]['warnings'],'evidence':evidence,'empty_evidence':evidence[-1] if not holdings else None})
            expected=Result.model_validate({'identity':{'kind':'stable','value':'123456','evidence':refs['identity']},'batches':batches}).model_dump(mode='json')
            for batch in expected['batches']:batch['as_of']='$acquired_at'
            fixture['expected']=expected
        (HERE/'tests').mkdir(exist_ok=True)
        (HERE/'tests'/f'{name}.json').write_text(json.dumps(fixture,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\r\n')
    print('Rebuilt static Bybit manifest and compiled proof declarations.')


if __name__=='__main__':main()

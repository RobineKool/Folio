"""Reference project generator, not a native connector. All fixtures are synthetic."""
from pathlib import Path
from .package import canonical, digest, read_json
from .protocol import parse_result
from .runtime import parse_rules


def policy():
    return {'format_version':2,'id':'org.folio.bybit.fund','version':'1.0.0','min_app':'0.3.1',
        'service':'bybit.international.mainnet','origin':'https://api.bybit.com','auth':{'kind':'bybit_v5_hmac'},
        'read_only_basis':'Bybit V5 官方只读密钥预检；只查询当前凭证用户的 FUND 全币种余额，不查询其他用户，不包含交易、转账、提币操作。',
        'identity':{'operation':'identity','subject':'result.userID','read_only':{'path':'result.readOnly','equals':1}},
        'operations':{
            'identity':{'method':'GET','path':'/v5/user/query-api','checks':[{'path':'retCode','equals':0}],
                'read_only_basis':'https://bybit-exchange.github.io/docs/v5/user/apikey-info ：只读取密钥信息；主程序核验 readOnly=1。'},
            'fund':{'method':'GET','path':'/v5/asset/transfer/query-account-coins-balance',
                'constants':{'accountType':'FUND','withBonus':'0'},
                'checks':[{'path':'retCode','equals':0},{'path':'result.accountType','equals':'FUND'}],
                'subject_path':'result.memberId','rows':'result.balance',
                'fields':{'coin':'coin','quantity':'walletBalance'},'metadata':{'account_type':'result.accountType'},
                'empty_is_complete':True,
                'read_only_basis':'https://bybit-exchange.github.io/docs/v5/asset/balance/all-balance ：coin 留空返回所有币种；memberId 留空仅当前凭证账户。'}},
        'scopes':{'fund':{'operation':'fund','evidence':['fund'],'label':'FUND 资金账户',
            'description':'仅当前凭证用户的资金账户余额，排除赠金。不含 UNIFIED 交易账户、Earn、借贷与衍生品，也不代表完整 Bybit 总资产。',
            'symbol':'coin','quantity':'quantity','market':'crypto','unknown_market':'unmapped_bybit','category':'crypto',
            'assets':{'BTC':'BTC','ETH':'ETH','USDT':'USDT','USDC':'USDC'}}},
        'changes':'首版 FUND 数量快照；系统生成 HMAC 只读密钥，其他地区域名和 RSA 暂不支持。'}


def example(ident='dev.example.bybit', policy_document=None):
    value=policy()
    manifest={'id':ident,'name':'Bybit 国际版 · 资金账户','author':'Example Developer','version':'1.0.0',
        'protocol_version':2,'min_app':'0.3.1','description':value['scopes']['fund']['description'],
        'license':'MIT','source_url':'https://bybit-exchange.github.io/docs/v5/asset/balance/all-balance',
        'parser':{'kind':'rules','entry':'rules.json'},'capabilities':['api'],'api_policy':value['id'],
        'api_policy_hash':digest(canonical(value)),'operations':['fund'],'scopes':['fund'],
        'access':[{'data':'api_credentials','purpose':'主程序核验只读权限并签名；密钥和 Secret 不交给解析器。'},
                  {'data':'api_response','purpose':'本机解析裁剪后的 FUND 币种余额；身份预检与 API Key 字段不传入。'}],
        'tests':['tests/balances.json','tests/empty.json','tests/negative.json']}
    rules={'version':2,'fields':{'as_of':{'field':'acquired_at','type':'date'}},
        'assert':[{'left':{'field':'responses.fund.complete'},'op':'eq','right':{'literal':True}}],
        'batches':[{'scope':'fund','kind':'quantity','evidence':['fund'],
            'table':'responses.fund.inventories.fund','empty_field':'responses.fund.complete',
            'columns':{**{k:{'field':k} for k in ['market','symbol','category','currency']},
                'name':{'field':'symbol'},'quantity':{'field':'quantity','type':'decimal'}}}]}
    rows=[{'market':'crypto','symbol':'BTC','quantity':'0.02','currency':'USD','category':'crypto'},
          {'market':'unmapped_bybit','symbol':'SYNTHETIC','quantity':'3','currency':'USD','category':'crypto'}]
    def fixture(items):return {'acquired_at':'2026-01-01T00:00:00+00:00','responses':{'fund':{'complete':True,'inventories':{'fund':items}}}}
    files={'manifest.json':canonical(manifest),'rules.json':canonical(rules),'policy-request.json':canonical(value)}
    for name,items in [('balances',rows),('empty',[])]:
        payload=fixture(items)
        expected=parse_result(parse_rules(rules,payload),2).model_dump(mode='json')
        files['tests/'+name+'.json']=canonical({'input':payload,'expected':expected})
    files['tests/negative.json']=canonical({'input':fixture([{**rows[0],'quantity':'-1'}]),'expect_error':True})
    if policy_document:
        if read_json(policy_document)['policy']!=value:raise ValueError('策略样例版本不一致。')
        manifest['policy_file']='service.folio-policy';files['service.folio-policy']=policy_document
        files['manifest.json']=canonical(manifest)
    return files

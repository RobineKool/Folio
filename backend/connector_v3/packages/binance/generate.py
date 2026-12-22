"""Static Binance declarations and wallet replays; never imported by host."""
import copy
import json
import re
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT))
from backend.adapters.package import canonical,digest
from backend.connector_v3.http import HttpSpec,project
from backend.connector_v3.http_evidence import HttpPortfolioProof
from backend.connector_v3.schema import Manifest,Result
from backend.connector_v3.evidence import validate_method_proofs
from backend.connector_v3.credentials import validate_manifest

HERE=Path(__file__).resolve().parent
SCOPES=['spot','funding','earn']
ALL_SCOPES=[*SCOPES,'stocks']
STABLES=['USDT','USDC','FDUSD','DAI','TUSD','USDP','USD1','U']
DENIED=['enableWithdrawals','enableInternalTransfer','enableMargin','enableFutures',
        'permitsUniversalTransfer','enableVanillaOptions','enableFixApiTrade',
        'enableSpotAndMarginTrading','enablePortfolioMarginTrading']
PERMISSIONS={'ipRestrict':False,'createTime':1623840271000,'enableReading':True,
             **{name:False for name in DENIED},'enableFixReadOnly':False}


def alias(name):return re.sub(r'(?<!^)(?=[A-Z])','_',name).lower()


def wire_proof(raw):
    # Keep the exact 4.0.1 wire schema when rebuilding this release.
    proof = HttpPortfolioProof.model_validate(raw).model_dump(mode='json')
    for scope in proof['scopes'].values():
        scope.update(operation=None, symbol=None, quantity=None, unique=[], catalog=None, assets={})
    return proof


def build():
    auth={'kind':'hmac_sha256','key':'api_key','secret':'api_secret','key_header':'X-MBX-APIKEY',
          'signature_parameter':'signature','timestamp_parameter':'timestamp','parts':[{'source':'query'}],
          'external_clock':{'path':'/api/v3/time','server_time':'serverTime','error':'code','equals':-1021,'status':400}}
    operations={};rules={}
    def operation(name,path,fields,rows=None,*,method='GET',paged=False,subject=None,checks=None,unique=None):
        spec=HttpSpec.model_validate({'origin':'https://api.binance.com','path':path,'method':method,
            'auth':auth,'constants':{'recvWindow':20000,**({'size':100} if paged else {})},
            'parameters':{'current':'page'} if paged else {},'fields':fields,'rows':rows or {}})
        operations[name]={'capability':'http.request','purpose':'只读账户查询：'+path,
            'spec':spec.model_dump(mode='json'),'parameters':{'page':{
                'label':'页码','type':'integer','required':True,'minimum':1,'maximum':100}} if paged else {}}
        rules[name]={'checks':checks or [],'rows':'items' if rows else None,'subject':subject,'unique':unique or []}
        if paged:rules[name].update(numbered_pages={'argument':'page','total_field':'total','size_parameter':'size'},max_pages=100)
    def fields(*names):return {alias(name):{'path':name} for name in names}
    operation('identity','/api/v3/account',fields('uid','accountType'))
    rules.pop('identity')
    # Reject unknown keys, including unknown false-valued flags. Two explicitly
    # versioned shapes cover the previous and current official response forms.
    earlier={k:v for k,v in PERMISSIONS.items() if k not in ('enableFixApiTrade','enableFixReadOnly','enablePortfolioMarginTrading')}
    permission_fields={**{alias(k):{'path':k,'optional':k in ('enableFixApiTrade','enableFixReadOnly','enablePortfolioMarginTrading')} for k in PERMISSIONS},
                       'shape':{'path':'$','kind':'keys'}}
    current_shape=canonical(sorted(PERMISSIONS)).decode()
    current_only={'when_operation':'authorization','when_field':'shape','when_values':[current_shape]}
    checks=[{'field':'shape','kind':'one_of','values':[current_shape,canonical(sorted(earlier)).decode()]},
            {'field':'enable_reading','kind':'one_of','values':[True]},
            {'field':'enable_fix_read_only','kind':'one_of','values':[False,True],**current_only}]
    checks += [{'field':alias(k),'kind':'one_of','values':[False],
                **(current_only if k in ('enableFixApiTrade','enablePortfolioMarginTrading') else {})} for k in DENIED]
    operation('authorization','/sapi/v1/account/apiRestrictions',permission_fields,checks=checks)
    operation('spot','/api/v3/account',fields('uid','accountType'),
        {'items':{'path':'balances','fields':fields('asset','free','locked'),'max_rows':10000}},subject='uid',unique=['asset'],
        checks=[{'field':'account_type','kind':'one_of','values':['SPOT']}])
    operation('funding','/sapi/v1/asset/get-funding-asset',{},
        {'items':{'path':'$','fields':fields('asset','free','locked','freeze','withdrawing'),'max_rows':10000}},method='POST',unique=['asset'])
    operation('flexible','/sapi/v1/simple-earn/flexible/position',fields('total'),
        {'items':{'path':'rows','fields':fields('asset','productId','totalAmount','cumulativeTotalRewards'),'max_rows':100}},paged=True,unique=['product_id'])
    rules['flexible']['accruals']=[{'quantity':'total_amount','counter':'cumulative_total_rewards'}]
    operation('locked','/sapi/v1/simple-earn/locked/position',fields('total'),
        {'items':{'path':'rows','fields':fields('asset','positionId','amount'),'max_rows':100}},paged=True,unique=['position_id'])
    operation('stock_history','/sapi/v1/equity/trade/history',fields('total','page','size'),
        {'items':{'path':'rows','fields':fields('executionId','symbol','side','qty','executionAt','updatedAt'),'max_rows':100}},
        paged=True,unique=['execution_id','updated_at'],checks=[{'field':'size','kind':'one_of','values':[100]}])
    operations['stock_history']['spec']['parameters'].update(startTime='start',endTime='end')
    operations['stock_history']['parameters'].update({name:{'label':label,'type':'integer','required':True,
        'minimum':0,'maximum':9007199254740991} for name,label in [('start','窗口起点'),('end','窗口终点')]})
    rules['stock_history'].update(windows={'start_argument':'start','end_argument':'end','seconds':604800})
    rules['stock_history']['numbered_pages']['page_field']='page'
    operations['opening']={'capability':'portfolio.baseline.read','purpose':'读取本连接用户确认的完整股票基线',
        'spec':{'scope':'stocks'}}
    quote_spec=HttpSpec.model_validate({'origin':'https://api.binance.com','path':'/sapi/v1/equity/market/quote',
        'auth':{'kind':'header','key':'api_key','key_header':'X-MBX-APIKEY'},'parameters':{'symbol':'symbol'},
        'max_bytes':65536,'fields':fields('symbol','bidPrice','askPrice')})
    operations['stock_quote']={'capability':'http.request','purpose':'持仓独立核验后，仅按股票代码读取最新买卖报价',
        'spec':quote_spec.model_dump(mode='json'),'parameters':{'symbol':{'label':'已核验股票代码','type':'string',
            'required':True,'max_length':80}}}
    crypto={'market':'crypto','category':'crypto','currency':'USD'}
    stable={'market':'crypto','category':'stablecoin','currency':'USD'}
    uppercase='ABCDEFGHIJKLMNOPQRSTUVWXYZ';digits='0123456789'
    prefixes=[{'prefix':'','first_characters':uppercase+digits,'characters':uppercase+digits,'max_length':30,**crypto},
              {'prefix':'LD','first_characters':uppercase+digits,'characters':uppercase+digits,'max_length':30,
               'min_length':4,'market':'binance_receipt','category':'crypto','currency':'USD'}]
    stock={'prefix':'EQ_','strip_prefix':True,'first_characters':uppercase,'characters':uppercase+digits+'.-',
           'max_length':20,'market':'us_stock','category':'stock','currency':'USD'}
    source=lambda op,qs,**kw:{'operation':op,'symbol':'asset','quantities':qs,**kw}
    scopes={}
    for scope,sources in [('spot',[source('spot',['free','locked'])]),
                          ('funding',[source('funding',['free','locked','freeze','withdrawing'])]),
                          ('earn',[source('flexible',['total_amount'],group='flexible'),source('locked',['amount'],group='locked')])]:
        scopes[scope]={'evidence':sorted(['authorization',*(s['operation'] for s in sources)]),'sources':sources,'aggregate':True,
            'market':'crypto','unknown_market':'binance_unknown','category':'crypto',
            'instruments':{s:stable for s in STABLES},
            'instrument_prefixes':[*(copy.deepcopy(prefixes) if scope=='spot' else [prefixes[0],{**prefixes[1],'market':'binance_unknown'}]),*([stock] if scope=='funding' else [])],
            'warnings':['仅核对所选钱包的资产数量。']+(['Simple Earn 仅含活期与定期，不含双币、质押、RWUSD 等产品。'] if scope=='earn' else [])}
    # A complete funding read is independently proved before applying this
    # signed selection. Stocks have their own complete coverage and storage.
    # LDU is a single-letter exception. Never reinterpret unrelated tickers like LDO.
    scopes['spot']['instruments']['LDU']={**crypto,'market':'binance_receipt'}
    scopes['funding']['exclude_markets']=['us_stock']
    scopes['funding']['warnings'].append('本范围仅更新资金钱包非股票资产；股票须另选“真实美股（资金钱包）”，未选范围的旧持仓保留。')
    scopes['stocks']={'evidence':['authorization','stock_history'],'market':'us_stock','unknown_market':'binance_unknown',
        'category':'stock','positions':{'operation':'stock_history','baseline_operation':'opening','id':'execution_id',
            'symbol':'symbol','side':'side','quantity':'qty','executed_at':'execution_at','updated_at':'updated_at',
            'buy':'BUY','sell':'SELL','currency':'USD','quote':{'operation':'stock_quote','argument':'symbol',
                'symbol':'symbol','bid':'bid_price','ask':'ask_price'}},
        'warnings':['从已确认的完整时点基线与其后成交重建；拆股、转入转出等非成交变化须重新核对基线。',
            '发生后续成交的资产成本未知；报价失败保留数量，不假设手续费或价格为零。']}
    proof={'kind':'http_portfolio','identity_operation':'identity','identity_field':'uid',
        'identity_checks':[{'field':'account_type','kind':'one_of','values':['SPOT']}],
        'operations':rules,'scopes':scopes}
    proof=wire_proof(proof)
    history_proof=copy.deepcopy(proof)
    proof['operations'].pop('stock_history')
    proof['scopes']['stocks']=copy.deepcopy(proof['scopes']['funding'])
    proof['scopes']['stocks'].pop('exclude_markets')
    proof['scopes']['stocks']['instruments']={}
    proof['scopes']['stocks']['instrument_prefixes']=[stock]
    proof['scopes']['stocks']['include_markets']=['us_stock']
    proof['scopes']['stocks']['quote']={'operation':'stock_quote','argument':'symbol','symbol':'symbol',
        'bid':'bid_price','ask':'ask_price','market':'us_stock'}
    proof['scopes']['stocks']['warnings']=['直接读取资金钱包 EQ_ 股票当前数量，无需持仓基线；未知成本可在持仓中人工核对。',
        '独立报价失败保留数量和未知估值；拆股、转入转出等变化须重新同步持仓。']
    proof=wire_proof(proof)
    manifest=Manifest.model_validate({'id':'org.folio.binance','name':'币安','author':'持仓簿','license':'MIT','version':'4.0.1','min_app':'0.5.4',
        'description':'按理财、资金与现货核对币安总览。资金钱包中的真实美股可独立授权，支持从完整股票基线及后续成交重建股数。',
        'required_host_capabilities':['workflow.v1','http.v1','http.request','http.structure.v1','auth.hmac_sha256.v1',
            'auth.external_clock.v1','http.numbered_pages.v1','http.quantity_sources.v1','http.instruments.v1','portfolio.representations.v1','http.accrual.v1',
            'portfolio.baseline.v1','portfolio.baseline.read','http.position_reconstruction.v1','http.position_quotes.v1','auth.header.v1','portfolio.scoped_coverage.v1',
            'portfolio.representation_prefixes.v1','http.inventory_filters.v1','http.quantity_quotes.v1','portfolio.storage_partitions.v1'],
        'coverage':{'spot':{'label':'现货钱包资产','remaining_holdings':True,'scopes':['spot']},
            'earn':{'label':'Simple Earn 资产','remaining_holdings':True,'scopes':['earn']},
            'funding':{'label':'资金钱包非股票资产','remaining_holdings':True,'scopes':['funding']},
            'equities':{'label':'美股持仓','holdings':[{'market':'us_stock'}],'scopes':['stocks']}},
        'credentials':{'api_key':{'label':'API Key','description':'本人账户的只读 HMAC Key，须关闭交易、划转、提现等权限。'},
            'api_secret':{'label':'API Secret','description':'仅由本机宿主在签名声明的只读目标使用，不交给适配包。'}},
        'scopes':{scope:{'label':{'spot':'现货','funding':'资金','earn':'理财','stocks':'真实美股（资金钱包）'}[scope],
            'description':{'spot':'现货钱包 free + locked。保留明确的 LD 凭证原始份额。','funding':'资金钱包（非股票）余额包括 free + locked + freeze + withdrawing。EQ_ 股票数量单独识别。',
                'earn':'Simple Earn 完整分页读取活期与定期本金，分别保存数量分项。','stocks':'普通 API 直接读取 EQ_ 当前余额，无需基线；成交重建方式才需要完整时点基线。'}[scope],
            'kind':'quantity','covers':['equities'] if scope=='stocks' else [scope],
            'storage_partition':'funding_balance' if scope=='funding' else None,
            'identity_partition':'funding' if scope=='stocks' else scope,
            'representations':[{'market':'binance_receipt','symbol':'LDU','target_scope':'earn',
                'target_market':'crypto','target_symbol':'U','group':'flexible','label':'对应 Simple Earn 活期 U'}] if scope=='spot' else [],
            'representation_prefixes':[
                {'market':'binance_receipt','prefix':'LD','target_scope':'earn','target_market':'crypto',
                 'group':'flexible','label':'对应 Simple Earn 活期','max_age_seconds':86400}] if scope=='spot' else []} for scope in ALL_SCOPES},
        'methods':{'api':{'label':'只读 API','kind':'api','identity_namespace':'uid','scopes':ALL_SCOPES,'default_scopes':ALL_SCOPES,
            'operations':[name for name in operations if name not in ('stock_history','opening')],'proof':proof,'progress':{'identity':'核对来源账户','reading':'读取并独立核对所选钱包'}},
            'stock_history':{'label':'股票成交重建（高级）','kind':'api','identity_namespace':'uid','scopes':ALL_SCOPES,'default_scopes':['stocks'],
                'baseline':{'scope':'stocks','label':'股票成交重建的起始持仓','description':'用于从其后的成交重建股数，不仅用于成本；普通余额同步请选择“只读 API”。',
                    'market':'us_stock','currency':'USD','categories':['stock','etf']},
                'operations':list(operations),'proof':history_proof,
                'progress':{'identity':'核对来源账户','reading':'从已确认的完整基线与后续成交重建持股'}}},
        'operations':operations,'tests':['tests/'+n+'.json' for n in ['spot','funding','earn','stocks','all','all-with-stocks','empty','permission-rejected','identity-changed','accrual']],
        'changes':'使用签名分区名称理财、资金、现货。保持原有同步范围及对应关系。'})
    validate_manifest(manifest);validate_method_proofs(manifest)
    return manifest


def synthetic():
    return {'identity':{'uid':123456,'accountType':'SPOT'},'authorization':copy.deepcopy(PERMISSIONS),
        'spot':{'uid':123456,'accountType':'SPOT','balances':[{'asset':'BTC','free':'1','locked':'0'},
            {'asset':'LDBTC','free':'9','locked':'1'},{'asset':'LDUNKNOWN','free':'1','locked':'0'}]},
        'funding':[{'asset':'USDC','free':'10','locked':'1','freeze':'2','withdrawing':'3'},
                   {'asset':'EQ_AAPL','free':'0.1','locked':'0.2','freeze':'0','withdrawing':'0'}],
        'flexible':{'rows':[{'asset':'BTC','productId':'BTC001','totalAmount':'2','cumulativeTotalRewards':'0.1'},
                            {'asset':'BTC','productId':'BTC002','totalAmount':'0.125','cumulativeTotalRewards':'0.02'}],'total':2},
        'locked':{'rows':[{'asset':'BTC','positionId':123,'amount':'0.375'}],'total':1}}


def files():
    manifest=build();result={'manifest.json':manifest.model_dump(mode='json'),'proof.json':manifest.methods['api'].proof,
        'stock-history-proof.json':manifest.methods['stock_history'].proof}
    wallet_proof=copy.deepcopy(manifest.methods['api'].proof)
    wallet_proof['scopes'].pop('stocks')
    result['wallet-proof.json']=wallet_proof
    # These monetary facts are independent fixed oracle values. The new parser
    # and verifier never generate their own expected balances.
    holdings={'spot':[('crypto','BTC','crypto','1'),('binance_receipt','LDBTC','crypto','10'),('binance_receipt','LDUNKNOWN','crypto','1')],
        'funding':[('crypto','USDC','stablecoin','16')],
        'earn':[('crypto','BTC','crypto','2.5')],'stocks':[('us_stock','AAPL','stock','0.3')]}
    for name in ['spot','funding','earn','stocks','all','all-with-stocks','empty','permission-rejected','identity-changed','accrual']:
        selected=ALL_SCOPES if name=='all-with-stocks' else SCOPES if name in ('all','empty') else ['earn'] if name=='accrual' else [name] if name in ALL_SCOPES else ['spot']
        proof=manifest.methods['api'].proof
        required=sorted({op for s in selected for op in proof['scopes'][s]['evidence']})
        sequence=['identity',*required,*required,'identity'];values=synthetic();transcript=[];refs={}
        if name=='all-with-stocks':
            values['spot']['balances'].extend([{'asset':'LDU','free':'11','locked':'0'},
                                               {'asset':'USDC','free':'1.25','locked':'0'}])
            values['flexible']['rows'].append({'asset':'U','productId':'U001','totalAmount':'12','cumulativeTotalRewards':'1'})
            values['flexible']['total']=3
        if name=='permission-rejected':values['authorization']['permitsUniversalTransfer']=True;sequence=['identity','authorization']
        if name=='empty':
            values['spot']['balances']=[];values['funding']=[]
            for op in ('flexible','locked'):values[op]={'rows':[],'total':0}
        for index,opname in enumerate(sequence):
            op=manifest.operations[opname];value=copy.deepcopy(values[opname]);args={'page':1} if opname in ('flexible','locked') else {}
            if name=='identity-changed' and index==len(sequence)-1:value['uid']=654321
            if name=='accrual' and opname=='flexible' and refs.get(opname):
                value['rows'][0].update(totalAmount='2.000000000001',cumulativeTotalRewards='0.100000000001')
            transcript.append({'request':{'capability':'http.request','spec':op.spec,'arguments':args},
                'response':{'data':{'response':project(value,HttpSpec.model_validate(op.spec)),'response_hash':digest(canonical(value))},'complete':False,'empty':False}})
            refs.setdefault(opname,[]).append('r'+str(index+1))
        fixture={'context':{'connection_id':'synthetic-api','account_id':'synthetic-account','method':'api','scopes':selected},'transcript':transcript}
        if name in ('permission-rejected','identity-changed'):fixture['error']='IDENTITY' if name=='identity-changed' else 'INCOMPLETE'
        else:
            batches=[]
            for scope in sorted(selected):
                rows=[] if name=='empty' else [{'market':m,'symbol':s,'name':s,'category':c,'currency':'USD','quantity':q} for m,s,c,q in holdings[scope]]
                if name=='all-with-stocks':
                    for wallet,market,symbol,category,quantity in [('spot','binance_receipt','LDU','crypto','11'),
                            ('spot','crypto','USDC','stablecoin','1.25'),('earn','crypto','U','stablecoin','12')]:
                        if wallet==scope:
                            rows.append(dict(market=market,symbol=symbol,name=symbol,category=category,currency='USD',quantity=quantity))
                    rows.sort(key=lambda row:row['symbol'])
                if name=='accrual':rows[0]['quantity']='2.500000000001'
                evidence=[refs[n][-1] for n in proof['scopes'][scope]['evidence']]
                batches.append({'scope':scope,'kind':'quantity','as_of':'2026-01-01T00:00:00Z','timestamp_kind':'retrieved',
                    'holdings':rows,'evidence':evidence,'empty_evidence':evidence[-1] if not rows else None,'warnings':proof['scopes'][scope]['warnings']})
            expected=Result.model_validate({'identity':{'kind':'stable','value':'123456','evidence':refs['identity']},'batches':batches}).model_dump(mode='json')
            for batch in expected['batches']:batch['as_of']='$acquired_at'
            fixture['expected']=expected
        result['tests/'+name+'.json']=fixture
    return result


def main():
    for name,value in files().items():
        p=HERE/name;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\r\n')
    print('Rebuilt Binance 4.0.1 declarations and ten offline replays.')


if __name__=='__main__':main()

from copy import deepcopy
def fund_policy():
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

def condition(path, kind, error, **kwargs):
    return dict(path=path, kind=kind, error=error, **kwargs)


def policy():
    value=fund_policy()
    value.update(id='org.folio.bybit.accounts',version='1.0.1',min_app='0.3.3',repeat_inventory=True,
        changes='支持 UTA 2.0 逐仓模式的纯现货余额；逐仓账户不使用不适用的账户汇总字段，仍核验逐币种借贷、保证金及全部合约和期权持仓。请求端点和权限范围不变。',
        read_only_basis='Bybit V5 官方文档核验的只读 GET 接口；主程序确认 Read-Only 和稳定用户身份。只查询用户选择的范围及其核验所需证据。禁止交易、借款、质押、赎回和转账操作。')
    ops=value['operations']
    def op(path, documentation, **kwargs):
        return dict(method='GET',path=path,checks=[{'path':'retCode','equals':0}],
            read_only_basis='https://bybit-exchange.github.io/docs/v5/'+documentation+' ：只读完整查询，不指定用户 ID 或资产过滤条件。',**kwargs)
    ops['account']=op('/v5/account/info','account/account-info',guards=[
        condition('result.unifiedMarginStatus','one_of','API_ACCOUNT_MODE',values=[5,6]),
        condition('result.marginMode','one_of','API_ACCOUNT_MODE',values=['REGULAR_MARGIN','ISOLATED_MARGIN']),
        condition('result.spotHedgingStatus','one_of','API_ACCOUNT_MODE',values=['OFF']),
    ],metadata={'mode':'result.marginMode','version':'result.unifiedMarginStatus'})
    cross_margin={'operation':'account','path':'mode','values':['REGULAR_MARGIN']}
    # Account-wide fields are not applicable in isolated mode (some are empty strings).
    # Per-coin debt/equity/margin guards and all four position inventories still apply.
    ops['unified']=op('/v5/account/wallet-balance','account/wallet-balance',constants={'accountType':'UNIFIED'},
        rows='result.list.0.coin',fields={'coin':'coin','quantity':'walletBalance'},empty_is_complete=True,
        guards=[condition('result.list','length','API_COVERAGE',length=1),
            condition('result.list.0.accountType','one_of','API_COVERAGE',values=['UNIFIED']),
            *[condition('result.list.0.'+f,'zero','API_DERIVATIVES',when=cross_margin) for f in ['totalPerpUPL','totalInitialMargin','totalMaintenanceMargin']],
            condition('result.list.0.totalEquity','equal_decimal','API_DERIVATIVES',other='result.list.0.totalWalletBalance',when=cross_margin)],
        row_guards=[*[condition(f,'zero','API_DEBT') for f in ['borrowAmount','spotBorrow','accruedInterest','bonus']],
            *[condition(f,'zero','API_DERIVATIVES') for f in ['unrealisedPnl','totalOrderIM','totalPositionIM','totalPositionMM','spotHedgingQty']],
            condition('equity','equal_decimal','API_DERIVATIVES',other='walletBalance')])
    cursor={'kind':'cursor','parameter':'cursor','next':'result.nextPageCursor','max_pages':30}
    # Full current linear market catalog fails closed if a new settlement coin appears.
    ops['linear_catalog']=op('/v5/market/instruments-info','market/instrument',public=True,
        constants={'category':'linear','limit':500},rows='result.list',fields={'symbol':'symbol','settle':'settleCoin'},
        pagination=cursor,max_rows=5000,row_guards=[condition('settleCoin','one_of','API_COVERAGE',values=['USDT','USDC'])])
    positions=[]
    for name,category,settle in [('linear_usdt','linear','USDT'),('linear_usdc','linear','USDC'),('inverse','inverse',None),('option','option',None)]:
        name='positions_'+name;positions.append(name)
        ops[name]=op('/v5/position/list','position',constants={'category':category,'limit':200,**({'settleCoin':settle} if settle else {})},
            rows='result.list',fields={'symbol':'symbol','size':'size'},pagination=cursor,empty_is_complete=True,
            row_guards=[condition('size','zero','API_DERIVATIVES')])
        ops[name]['checks'].append({'path':'result.category','equals':category})
    for name,category in [('earn_flexible','FlexibleSaving'),('earn_onchain','OnChain')]:
        ops[name]=op('/v5/earn/position','finance/earn/easy-onchain/position',constants={'category':category},
            rows='result.list',fields={'coin':'coin','quantity':'amount','product':'productId',**({'position':'id'} if category=='OnChain' else {})},
            empty_is_complete=True,row_guards=[condition('freezeDetails','length','API_STAKING',length=0)])
        if category=='OnChain':ops[name]['row_guards'] += [condition('status','one_of','API_STAKING',values=['Active']),
            condition('estimateStakeTime','one_of','API_STAKING',values=['']),condition('estimateRedeemTime','one_of','API_STAKING',values=[''])]
    ops['onchain_products']=op('/v5/earn/product','finance/earn/easy-onchain/product-info',public=True,
        constants={'category':'OnChain'},rows='result.list',empty_is_complete=True,
        fields={'product':'productId','coin':'coin','swap':'swapCoin','reward':'rewardDistributionType','category':'category'})
    base={k:deepcopy(v) for k,v in value['scopes']['fund'].items() if k not in ('operation','evidence','label','description')}
    # Unknown receipt tokens retain their own identities and remain unpriced until mapped.
    base['assets'].update(SOL='SOL',BTC='BTC',ETH='ETH')
    value['scopes']['fund']['description']='FUND 全币种资金账户余额，排除赠金。其他范围需单独勾选；LST 凭证保持自身币种，不折算并重复计入质押本金。'
    value['scopes']['unified']={**deepcopy(base),'operation':'unified','evidence':['account','linear_catalog',*positions,'unified'],
        'label':'UNIFIED 统一交易账户（现货）',
        'description':'UTA 2.0 普通全仓或逐仓模式下的纯现货余额。需余额及合约、期权持仓读取权限以排除衍生品；有借贷、赠金、保证金占用或现货对冲时拒绝导入。',
        'warnings':['仅已核验的 UTA 2.0 普通全仓 / 逐仓纯现货余额；不支持借贷、合约、期权、组合保证金或现货对冲。']}
    value['scopes']['earn_flexible']={**deepcopy(base),'operation':'earn_flexible','evidence':['earn_flexible'],
        'label':'活期理财（本金）','description':'FlexibleSaving 全币种在投本金，需 Earn 读取权限。不含待分配收益、固定储蓄和结构化理财；借贷抵押冻结时拒绝导入。',
        'aggregate':True,'unique':['product'],
        'warnings':['活期理财仅计在投本金；待分配收益不计入，已发放收益随接收账户余额同步。']}
    value['scopes']['earn_onchain']={**deepcopy(base),'operation':'earn_onchain','evidence':['earn_onchain','onchain_products'],
        'label':'链上质押（非 LST 本金）',
        'description':'OnChain 中 Active、无冻结且已核验为非 LST 的质押本金，需 Earn 读取权限。不含未结算收益；处理中或未知产品会阻止本次导入。bbSOL 等 LST 通过资金/交易账户凭证余额导入。',
        'aggregate':True,'unique':['position'],
        'catalog':{'operation':'onchain_products','key':'product','row_key':'product','symbol':'coin','guards':[
            condition('category','one_of','API_STAKING',values=['OnChain']),
            condition('swap','one_of','API_STAKING',values=['']),
            condition('reward','one_of','API_STAKING',values=['Simple','Compound'])]},
        'warnings':['链上质押仅计已确认的非 LST 在投本金；不累加 totalPnl，避免重复计入已发放收益。']}
    return value


def synthetic_responses(*, isolated=False):
    """Operation-keyed fixtures. All identities and balances are invented."""
    data={name:{'retCode':0,'result':{'list':[],'nextPageCursor':''}} for name in policy()['operations']}
    data['identity']={'retCode':0,'result':{'readOnly':1,'userID':123456,'apiKey':'PRIVATE_SYNTHETIC'}}
    data['fund']={'retCode':0,'result':{'accountType':'FUND','memberId':'123456','balance':[{'coin':'USDT','walletBalance':'100'}]}}
    data['account']={'retCode':0,'result':{'unifiedMarginStatus':5,'marginMode':'REGULAR_MARGIN','spotHedgingStatus':'OFF'}}
    coin={'coin':'BTC','walletBalance':'0.2','equity':'0.2',**{k:'0' for k in ['borrowAmount','spotBorrow','accruedInterest','bonus','unrealisedPnl','totalOrderIM','totalPositionIM','totalPositionMM','spotHedgingQty']}}
    data['unified']={'retCode':0,'result':{'list':[{'accountType':'UNIFIED','coin':[coin],
        'totalEquity':'10000','totalWalletBalance':'10000','totalPerpUPL':'0','totalInitialMargin':'0','totalMaintenanceMargin':'0'}]}}
    if isolated:
        data['account']['result']['marginMode']='ISOLATED_MARGIN'
        data['unified']['result']['list'][0].update(totalInitialMargin='',totalMaintenanceMargin='')
    data['linear_catalog']['result']['list']=[{'symbol':'BTCUSDT','settleCoin':'USDT'},{'symbol':'BTCPERP','settleCoin':'USDC'}]
    for name,operation in policy()['operations'].items():
        if name.startswith('positions_'):data[name]['result']['category']=operation['constants']['category']
    data['earn_flexible']['result']['list']=[{'coin':'USDT','amount':qty,'productId':key,'claimableYield':'5','freezeDetails':[]} for key,qty in [('101','200'),('102','50')]]
    data['earn_onchain']['result']['list']=[{'coin':'ETH','amount':'1.2','productId':'201','id':'pos-1','totalPnl':'0.2',
        'status':'Active','estimateStakeTime':'','estimateRedeemTime':'','freezeDetails':[]}]
    data['onchain_products']['result']['list']=[{'productId':'201','coin':'ETH','swapCoin':'','rewardDistributionType':'Simple','category':'OnChain'}]
    return data

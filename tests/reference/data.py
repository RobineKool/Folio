from decimal import Decimal as D
from tests.reference.desktop import GROUPS, OTHER_GROUPS, HEADERS
ACCOUNT_URL = 'https://www.tencentwm.com/web/v3/account/account.shtml'


def statement_text():
    # Synthetic fixture: not the user's personal identity or statement contents.
    return '''市场/币种 美股/USD
账户号码 12345678 结单日期 2026-09-08
期末净资产 150.01 期末负债总额 0.00
期末股票市值 100.01 期末账户结余 50.00
期末待交收金额 -50.00
股票持仓明细
暂无数据
碎股持仓明细
AAA 测试甲 美国股票 USD 0.5000 0.5000 100.010 50.00 60.00% 30.00
2
BBB 测试乙 美国股票 USD 0.5000 0.0000 100.010 50.00 60.00% 30.00
期权做多持仓记录
暂无数据
期权做空持仓记录
暂无数据
沽空持仓明细
暂无数据
基金持仓明细
暂无数据
'''


def capture():
    return {'region': 'sg', 'identity': '99990001', 'logged_in': True, 'refreshed': True, 'version': 'V4.5.02',
        'counts': {**dict.fromkeys(OTHER_GROUPS, 0), GROUPS[0]: 1, GROUPS[1]: 1},
        'groups': {GROUPS[0]: {'rows': [], 'empty_confirmed': True, 'reported_count': 1},
            GROUPS[1]: {'headers': HEADERS[:], 'complete': True, 'reported_count': 1, 'rows': [
                {'name': '合成股票', 'cells': ['SYNTH', '0.4', '盘前-4.000', '-9.09%', '+0.100', 'USD', '40.000', '110.000', '100.00']}]} }}


def cash_capture(available='25.50', frozen='0.00'):
    data = capture()
    data.update(version='V4.6.12', cash={'panel': '美股资产', 'currency': 'USD', 'complete': True, 'stable': True,
        'fields': {'净资产': str(D(40) + D(available) + D(frozen)), '股票市值': '40.00', '多头市值': '40.00',
            '空头市值': '0.00', '冻结资金': frozen, '可用现金': available, '可取现金': available}})
    data['counts'][GROUPS[0]] = 0
    data['groups'][GROUPS[0]]['reported_count'] = 0
    return data


def page():
    return {'url': ACCOUNT_URL, 'logged_in': True, 'visible': True, 'identity': '合成**账户',
        'total': '1,234.56', 'yesterday': '+0.30', 'cumulative': '+20.00', 'rows': [
            {'section': 'coin_fund_list', 'lines': ['合成货币基金 000001', '持有资产(元)', '234.56',
                '昨日收益(元)', '0.30', '累计收益(元)', '2.56']},
            {'section': 'etf_fund_list', 'lines': ['合成指数联接A 000002', '资产市值(元)', '1,000.00',
                '昨日浮动盈亏(元)', '0.00', '累计浮动盈亏(元)', '-50.00']}]}


def certificate_pages():
    return [
        '''腾讯理财通
基金资产持有明细
LiCaiTong Details of fund assets holding
截止2026年09月01日10时02分03秒，测试姓名(证件号码: 000000190001010000)
其通过腾讯理财通账户 (账号:123456789012345678), 在本公司开立的基金交易账户中记录
的基金资产合计人民币1,334.56元, 查询持有明细如下:
序号
NO.
基金名称
Fund name
基金代码
Fund code
查询份额
Fund shares
查询市值(元)
Market value(CNY)
01 测试指数ETF联接A 000001 2.50 1,234.56
02 测试货币A 000002 100.00 100.00
注意事项
查询份额是已确认份额。
编号(NO.): 202609010000000001
1 /
2''',
        '''腾安基金销售（深圳）有限公司
未确认在途交易可能影响实际资产数额。
编号(NO.): 202609010000000001
2 / 2''',
    ]


def text_with_activity():
    return statement_text().replace('股票持仓明细', '''股票交易明细
证券/编号 账户类型 市场 买/卖 数量 币种 价格 金额 成交时间 交收日期
BBB 测试乙 美国股票 美股 买入 0.5000 USD 100.0000 50.00 2026-09-08 2026-09-09
期权交易明细
暂无数据
股票持仓明细''', 1) + '''资金出入
业务标志 币种 金额 时间 备注
买入股票 USD -50.00 2026-09-08 BBB 测试乙
买入股票费用 USD -0.80 2026-09-08 BBB 测试乙
证券提存
业务类型 账户类型 证券 数量 时间 备注
暂无数据
沽空融资利息
暂无数据
总买入金额 50.00
总卖出金额 0.00
变动金额总计 -50.80
'''

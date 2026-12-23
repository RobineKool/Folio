"""Provider-owned DOM/proof source for the combined development manifest.

The real QR acceptance and source identity continuity are still pending.
This component preserves the frozen native reader's seven-line fund inventory.
"""
import json
import re
from pathlib import Path

ROOT=Path(__file__).resolve().parent
NOTE='理财通网页市值；份额、单位净值、净值日期和成本未知。'
WARNINGS=[
    '网页市值快照：时间为本次读取时间，平台未提供市值所属日期；不代表实时行情。',
    '份额、单位净值和成本未知；不沿用旧份额估值，不用累计收益反推成本。',
    '仅包含页面可核对的基金资产，不代表全部微信资产；在途金额以平台展示口径为准。',
]


def declarations():
    layout={'pages':{'account':{'rule':'account','responses':['assets'], 'guards':[
        {'selector':'.js-login-out','text':'退出','error':'LOGIN_REQUIRED'},
        {'selector':'.btn-login','present':False,'error':'LOGIN_REQUIRED'},
        {'selector':'.js-data-product_balance','error':'INCOMPLETE'}]}},
        'views':{
            'identity':{'page':'account','root':'#account_info_wrap','max_rows':1,
                'fields':{'subject':{'selector':'.name','max_chars':100}}},
            'summary':{'page':'account','root':'.js-show-right-account-info .property-box','max_rows':1,'fields':{
                'total':{'selector':'.js-data-product_balance','max_chars':40},
                'yesterday':{'selector':'.js-data-html_yesterday_profit var','required':False,'max_chars':40},
                'cumulative':{'selector':'.js-data-html_sum_profit var','required':False,'max_chars':40}}},
            'inventory':{'page':'account','root':'#my_fund_list','rows':'.c-box','max_rows':1000,'fields':{
                'section':{'selector':':scope','attribute':'id','parent':True},
                'lines':{'selector':':scope','max_chars':2000}}}},'controls':{}}
    number=lambda field,optional=False:{'field':field,'scale':2,'optional':optional,'unknown':['计算中','--','—','']}
    groups=[]
    # Blank lines and surrounding whitespace are ignored by the old reader.
    # Every nonblank line still has exactly one declared financial role.
    gap=r'[^\S\r\n]*(?:\r?\n[^\S\r\n]*)+'
    for section,labels in [
        ('coin_fund_list',['持有资产(元)','昨日收益(元)','累计收益(元)']),
        ('etf_fund_list',['资产市值(元)','昨日浮动盈亏(元)','累计浮动盈亏(元)'])]:
        pattern=gap.join([r'(?P<name>[^\r\n]{1,150}?)[^\S\r\n]+(?P<symbol>[0-9]{6})',
            re.escape(labels[0]),r'(?P<value>[^\r\n]{1,40})',re.escape(labels[1]),
            r'(?P<daily>[^\r\n]{1,40})',re.escape(labels[2]),r'(?P<cumulative>[^\r\n]{1,40})'])
        def cell(group):return {'field':'lines','capture':{'pattern':pattern,'group':group}}
        def amount(group):return {**number('lines'),'capture':cell(group)['capture']}
        groups.append({'when':{'cell':{'field':'section'},'values':[section]},
            'symbol':cell('symbol'),'name':cell('name'),'value':amount('value'),'market':'cn_fund',
            'category':'money_fund' if section=='coin_fund_list' else 'other','note':NOTE,
            'returns':{'daily':amount('daily'),'cumulative':amount('cumulative'),
                'daily_label':labels[1],'cumulative_label':labels[2]}})
    proof={'kind':'browser_portfolio','scope':'web_holdings','identity_operation':'web_identity',
        'identity':{'field':'subject'},'identity_kind':'weak',
        'summary_operation':'web_summary','total':number('total'),
        'reported_totals':{'daily':number('yesterday',True),'cumulative':number('cumulative',True),
            'daily_label':'昨日收益(元)','cumulative_label':'累计收益(元)'},
        'table_operation':'web_inventory','groups':groups,'currency':'CNY','warnings':WARNINGS,'read_order':'summary_first'}
    return layout,proof


def generate():
    for name,value in zip(('web-layout.json','web-proof.json'),declarations()):
        (ROOT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':generate()

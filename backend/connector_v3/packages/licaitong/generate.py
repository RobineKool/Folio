"""Deterministic package declarations/replays; all document values are synthetic.

Expected amounts are fixed inputs, never obtained from the Wasm parser. The
independent Python baseline comparison is in test_connector_v3_licaitong.py.
"""
import copy
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def pages(day='09',account='123456789012345678',document='202609090000000001'):
    return [f'''腾讯理财通
基金资产持有明细
LiCaiTong Details of fund assets holding
截止2026年09月{day}日10时02分03秒，合成测试姓名(证件号码: 000000190001010000)
其通过腾讯理财通账户 (账号:{account}), 在本公司开立的基金交易账户中记录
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
编号(NO.): {document}
1 / 2''',f'''腾安基金销售（深圳）有限公司
未确认在途交易可能影响实际资产数额。
编号(NO.): {document}
2 / 2''']


def observation(source,hash='a'*64):return {'text':'\n'.join(source),'pages':source,'source_hash':hash}


def batch(proof,day,ref):
    return {'scope':'holdings','kind':'quantity_value','as_of':f'2026-09-{day}T10:02:03+08:00',
        'timestamp_kind':'source','valuation':'source','evidence':[ref],
        'holdings':[
            {'symbol':'000001','name':'测试指数ETF联接A','market':'cn_fund','currency':'CNY','category':'other',
                'risk':'unclassified','quantity':'2.50','value':'1234.56','note':proof['note']},
            {'symbol':'000002','name':'测试货币A','market':'cn_fund','currency':'CNY','category':'money_fund',
                'risk':'unclassified','quantity':'100.00','value':'100.00','note':proof['note']}],
        'totals':{'CNY':'1334.56'},'warnings':proof['warnings']}


def generate():
    proof=json.loads((ROOT/'certificate-proof.json').read_text(encoding='utf-8'))
    file_spec={'format':'pdf','max_bytes':12582912,'proof':proof}
    manifest={'format_version':2,'protocol_version':3,'id':'org.folio.licaitong','name':'理财通','author':'持仓簿',
        'description':'理财通迁移开发构建：网页市值与资产证明 PDF/邮件规则在包内执行；网页身份连续性、账户迁移和真实样本验收仍在进行。',
        'license':'MIT','version':'2.1.0','min_app':'0.6.0','entry':'connector.wasm',
        'required_host_capabilities':['workflow.v1','file.read_text','mail.attachments','file.paged_portfolio.v1'],
        'coverage':{'funds':{'label':'基金资产','holdings':[{'market':'cn_fund','currency':'CNY'}]}},
        'scopes':{'holdings':{'label':'基金资产证明','description':'证明截止时已确认的基金份额与人民币查询市值；净值和成本未知。',
            'kind':'quantity_value','covers':['funds'],'identity_partition':'holdings'}},
        'methods':{
            'file':{'label':'资产证明 PDF','kind':'file','identity_namespace':'certificate','scopes':['holdings'],
                'operations':['certificate'],'progress':{'reading':'正在读取并核对完整基金资产证明…'}},
            'mail':{'label':'资产证明邮件','kind':'mail','identity_namespace':'certificate','scopes':['holdings'],
                'operations':['mailbox','attachment'],'progress':{'reading':'正在读取并核对基金资产证明附件…'},
                'config':{
                    'mail_sender':{'label':'转发后实际 From 地址','description':'精确匹配收到的邮件头；不要填转发正文里的地址。',
                        'type':'string','required':True,'default':'Licaitong_kf@tencent.com','max_length':180},
                    'mail_subject':{'label':'主题包含','description':'原始主题为腾讯理财通持有明细证明；可按转发后的主题调整。',
                        'type':'string','required':True,'default':'腾讯理财通持有明细证明','max_length':180}}}},
        'operations':{
            'certificate':{'capability':'file.read_text','purpose':'读取用户为本次运行选择的完整原始资产证明 PDF。','spec':file_spec},
            'mailbox':{'capability':'mail.attachments','purpose':'只读查询已授权投资邮箱中符合用户确认发件人与主题的 PDF。',
                'spec':{'sender':'Licaitong_kf@tencent.com','subject':'腾讯理财通持有明细证明','suffix':'.pdf','days':45,
                    'max_messages':50,'max_attachments':50,'sender_field':'mail_sender','subject_field':'mail_subject'}},
            'attachment':{'capability':'file.read_text','purpose':'读取本次获准查询生成的临时附件，逐页核对账户、份额、市值及汇总。',
                'parameters':{'handle':{'label':'本次运行的附件句柄','type':'string','required':True}},'spec':copy.deepcopy(file_spec)}},
        'software':[{'name':'腾讯理财通基金资产持有明细 PDF','methods':['file','mail'],
            'environment':'原始可提取文字的 1–30 页资产证明；加密文件需提供对应查看密码。','verified_versions':[],
            'note':'开发版已通过合成文档与旧解析器对照，真实样本和网页迁移尚待验收。'}],
        'tests':[],'source_url':'https://www.tencentwm.com/web/v3/account/account.shtml',
        'changes':'补充同一官网 .www.tencentwm.com 的域 Cookie 保存声明，避免已扫码状态在保存时被过滤；需重新审阅授权并首次扫码。网页仍为弱昵称、仅手动；PDF/邮件及金融解析不变，免扫码复用待真实复查。'}
    manifest.update(description='基金资产证明文件、邮件同步及手动网页读取。', changes='明示证明的等量成本确认条件和网页重复核验顺序。网页仅核对来源市值，不推算份额。')
    for how in ('file','mail'):
        manifest['methods'][how]['cost_policy']={'mode':'confirmed_equal_quantity.v1'}
    manifest['required_host_capabilities']+=['portfolio.cost_policy.v1','browser.read_order.v1','browser.v1','browser.portfolio.v1','browser.responses.v1',
        'browser.cache_query.v1','browser.json_form.v1','browser.navigate','browser.wait','browser.read']
    manifest['scopes']['web_holdings']={'label':'网页基金市值','description':'来源网页可核对的基金资产；份额、净值和成本未知，时间为读取时间。',
        'kind':'value','covers':['funds'],'identity_partition':'holdings'}
    layout=json.loads((ROOT/'web-layout.json').read_text(encoding='utf-8'))
    web_proof=json.loads((ROOT/'web-proof.json').read_text(encoding='utf-8'))
    network=json.loads((ROOT/'web-network.json').read_text(encoding='utf-8'))
    web_ops={
        'web_navigate':{'capability':'browser.navigate','purpose':'在独立受控 Edge 中打开官方资产页。','spec':{'page':'account'}},
        'web_ready':{'capability':'browser.wait','purpose':'等待用户扫码、来源登录守卫和本页资产查询。','spec':{'page':'account','milliseconds':2000}},
        'web_settle':{'capability':'browser.wait','purpose':'两轮完整读数之间等待来源稳定；未就绪则停止。','spec':{'page':'account','milliseconds':1000,'settle_ms':500}},
        **{'web_'+view:{'capability':'browser.read','purpose':purpose,'spec':{'view':view}} for view,purpose in [
            ('identity','只读可见昵称，用于本次手动核对；不作为稳定编号。'),
            ('summary','读取总资产及原始页头收益；与明细金额独立核对。'),
            ('inventory','读取支持基金区的完整七行明细；不读取隐藏账户、凭证或脚本对象。')]}}
    manifest['operations'].update(web_ops)
    manifest['methods']['web']={'label':'网页扫码（开发验收）','kind':'browser','identity_namespace':'web_display',
        'scopes':['web_holdings'],'operations':list(web_ops),'browser':{'network':network,**layout},'proof':web_proof,
        'progress':{'opening':'正在打开独立 Edge 资产页…','waiting':'请在独立窗口中用微信扫码；完成后将读取预览。',
            'reading':'正在核对两轮网页身份、总额与完整基金明细…'}}
    manifest['software'].append({'name':'腾讯理财通官方网页与独立 Microsoft Edge','methods':['web'],
        'environment':'Windows 受控浏览器；需兼容宿主来源框架。单次运行受总时限限制。',
        'verified_versions':[],'note':'开发验收：昵称为弱身份，自动计划尚未开放；真实扫码与来源连续性待验收。'})
    fixtures={}
    def request(op,args=None):
        operation=manifest['operations'][op]
        return {'capability':operation['capability'],'spec':copy.deepcopy(operation['spec']),'arguments':args or {}}
    def record(op,data,args=None,complete=True):return {'request':request(op,args),'response':{'data':data,'complete':complete}}
    def context(method):return {'connection_id':'synthetic-link','account_id':'synthetic-local-account','method':method,'scopes':['holdings']}
    def result(day='09',ref='r1',history=None):
        refs=[b['evidence'][0] for b in history or []]+[ref]
        return {'identity':{'kind':'stable','value':'123456789012345678','evidence':refs},
            'batches':[batch(proof,day,ref)],'history':history or []}
    fixtures['file']={'context':context('file'),'transcript':[record('certificate',observation(pages()))],'expected':result()}
    fixtures['missing-page']={'context':context('file'),'transcript':[record('certificate',observation(pages()[:1]),complete=False)],'error':'INCOMPLETE'}
    mixed=pages();mixed[1]=mixed[1].replace('202609090000000001','202609090000000002')
    fixtures['mixed-documents']={'context':context('file'),'transcript':[record('certificate',observation(mixed),complete=False)],'error':'INCOMPLETE'}
    items=[{'handle':'synthetic-newer','source_hash':'a'*64},{'handle':'synthetic-older','source_hash':'b'*64}]
    mail=[record('mailbox',{'items':items}),record('attachment',observation(pages()),{'handle':'synthetic-newer'}),
        record('attachment',observation(pages('08',document='202609080000000001'),'b'*64),{'handle':'synthetic-older'})]
    fixtures['mail-history']={'context':context('mail'),'transcript':mail,'expected':result(ref='r2',history=[batch(proof,'08','r3')])}
    duplicate=[record('mailbox',{'items':[items[0],{'handle':'synthetic-copy','source_hash':'a'*64}]}),copy.deepcopy(mail[1])]
    fixtures['mail-duplicate']={'context':context('mail'),'transcript':duplicate,'expected':result(ref='r2')}
    changed=copy.deepcopy(mail);changed[2]['response']['data']=observation(pages('08',account='123456789012345679'),'b'*64)
    fixtures['mail-account-changed']={'context':context('mail'),'transcript':changed,'error':'IDENTITY'}
    changed=copy.deepcopy(mail);changed[2]['response']['data']=observation(pages(document='202609090000000002'),'b'*64)
    fixtures['mail-same-cutoff']={'context':context('mail'),'transcript':changed,'error':'SOURCE_CHANGED'}
    changed=copy.deepcopy(mail);changed[2]['response']['data']['source_hash']='c'*64
    fixtures['mail-hash-changed']={'context':context('mail'),'transcript':changed,'error':'INCOMPLETE'}
    # Fixed synthetic web amounts, independent of the guest implementation.
    doc='d'*32
    web_data={'identity':[{'subject':'合成**账户'}],
        'summary':[{'total':'1,234.56','yesterday':'+0.30','cumulative':'+20.00'}],
        'inventory':[
            {'section':'coin_fund_list','lines':'合成货币基金 000001\n持有资产(元)\n234.56\n昨日收益(元)\n0.30\n累计收益(元)\n2.56'},
            {'section':'etf_fund_list','lines':'合成指数联接A 000002\n资产市值(元)\n1,000.00\n昨日浮动盈亏(元)\n0.00\n累计浮动盈亏(元)\n-50.00'}]}
    web_context={**context('web'),'scopes':['web_holdings']}
    def web_transcript(data=None):
        source=data or web_data
        records=[record('web_navigate',{'navigated':True},complete=False),
            record('web_ready',{'page':'account','ready':True,'document':doc},complete=False)]
        for turn in range(2):
            if turn:records.append(record('web_settle',{'page':'account','ready':True,'document':doc},complete=False))
            for view in ('identity','summary','inventory','identity'):
                records.append(record('web_'+view,{'page':'account','view':view,'document':doc,'items':copy.deepcopy(source[view])},complete=False))
        return records
    web_refs=['r'+str(n) for n in (3,4,5,6,8,9,10,11)]
    web_result={'identity':{'kind':'weak','value':'合成**账户','evidence':web_refs},'batches':[{
        'scope':'web_holdings','kind':'value','as_of':'$acquired_at','timestamp_kind':'retrieved','valuation':'source',
        'holdings':[
            {'symbol':'000001','name':'合成货币基金','market':'cn_fund','currency':'CNY','category':'money_fund','risk':'unclassified',
                'value':'234.56','note':web_proof['groups'][0]['note'],
                'reported_returns':{'daily_label':'昨日收益(元)','daily':'0.30','cumulative_label':'累计收益(元)','cumulative':'2.56'}},
            {'symbol':'000002','name':'合成指数联接A','market':'cn_fund','currency':'CNY','category':'other','risk':'unclassified',
                'value':'1000.00','note':web_proof['groups'][1]['note'],
                'reported_returns':{'daily_label':'昨日浮动盈亏(元)','daily':'0.00','cumulative_label':'累计浮动盈亏(元)','cumulative':'-50.00'}}],
        'totals':{'CNY':'1234.56'},'evidence':web_refs,'warnings':web_proof['warnings'],
        'reported_totals':{'currency':'CNY','daily_label':'昨日收益(元)','daily':'0.30','cumulative_label':'累计收益(元)','cumulative':'20.00'}}]}
    fixtures['web']={'context':web_context,'transcript':web_transcript(),'expected':web_result}
    for name,edit in [
        ('web-total-mismatch',lambda d:d['summary'][0].update(total='1234.55')),
        ('web-empty',lambda d:d.update(inventory=[])),
        ('web-unsupported',lambda d:d['inventory'][0].update(section='secure_fund_list'))]:
        source=copy.deepcopy(web_data);edit(source)
        fixtures[name]={'context':web_context,'transcript':web_transcript(source),'error':'INCOMPLETE'}
    switched=web_transcript();switched[5]['response']['data']['items'][0]['subject']='另一个合成账户'
    fixtures['web-identity-changed']={'context':web_context,'transcript':switched[:6],'error':'IDENTITY'}
    changed=web_transcript();changed[9]['response']['data']['items'][0]['lines']=changed[9]['response']['data']['items'][0]['lines'].replace('234.56','234.57')
    fixtures['web-second-read-changed']={'context':web_context,'transcript':changed[:10],'error':'INCOMPLETE'}
    manifest['tests']=['tests/'+name+'.json' for name in fixtures]
    def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    (ROOT/'tests').mkdir(exist_ok=True)
    write(ROOT/'manifest.json',manifest)
    for name,fixture in fixtures.items():write(ROOT/'tests'/(name+'.json'),fixture)


if __name__=='__main__':generate()

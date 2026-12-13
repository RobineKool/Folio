"""Provider-owned read-only web contract; no transaction or telemetry endpoints.

Public modules are the investigation basis. Anonymous loading and authenticated
QR/asset requests have separate acceptance records; this is not a login bypass.
"""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent
ORIGIN='https://www.tencentwm.com'
ASSET_PATH='/fcgi/lct_qry_all_category_asset.fcgi'
ACCOUNT_PATH='/web/v3/account/account.shtml'
LOGIN_PATH='/web/v3/widgets/loginIframe/wx_login.shtml'


def declaration():
    rules={}
    def add(name,path,resources,*,origin=ORIGIN,**options):
        rules[name]={'purpose':PURPOSES[name] if name in PURPOSES else '加载公开页面样式、脚本、字体或图片；不携带凭证。',
            'origin':origin,'path':path,'resources':resources,**options}
    cgi_mimes=['application/json','text/plain','text/html']
    add('account',ACCOUNT_PATH,['document'],credentials=True,mime_types=['text/html'])
    add('login_frame',LOGIN_PATH,['document'],frames='child',interactive_only=True,credentials=True,mime_types=['text/html'])
    token={'g_tk':{'label':'网站为本次只读查询生成的防伪值','type':'string','max_length':20}}
    def post(name,path,*,frames='main',body=None,constants=None,interactive_only=False,json_body=False):
        add(name,path,['xhr','fetch'],methods=['POST'],frames=frames,credentials=True,
            interactive_only=interactive_only,encoding='json' if json_body else 'form',
            **({'json_content_type':'application/x-www-form-urlencoded'} if json_body else {}),
            body=body or {},body_constants=constants or {},mime_types=cgi_mimes,max_bytes=4*1024*1024 if name=='assets' else 1024*1024)
    post('assets',ASSET_PATH,body=token)
    post('login_info','/app/v2.0/pc_fund_login_info.cgi',frames='any',body=token,constants={'get_user_type':'1'})
    post('profile','/app/v2.0/wxh5_fund_my_info.cgi',body=token)
    profit='/fbp/fund/v1/trpc.com.tencent.fit.fubillplat.query.vo.facade.FubillplatQueryVoService.'
    post('total_profit',profit+'QueryTotalAssetProfit',json_body=True)
    post('daily_profit',profit+'QuerySpecialAccountDayProfit',json_body=True,
        body={'time':{'label':'来源查询的日期 YYYYMMDD','type':'string','required':True,'max_length':8}})
    add('qr_image','/app/v2.0/pc_fund_qr_code_create.cgi',['image'],frames='child',interactive_only=True,
        credentials=True,query={'v':{'label':'二维码图片的随机刷新标记','type':'string','required':True,'max_length':30}},
        query_constants={'type':'1','channel_id':'2','domain_type':'2','domain':'www.tencentwm.com'},
        mime_types=['image/png','image/jpeg','image/gif'],max_bytes=512*1024)
    post('qr_poll','/app/v2.0/pc_fund_query_qr_code_state.cgi',frames='child',interactive_only=True,
        body=token,constants={'channel':'2','type':'1','_file':'scan','domain_type':'2','domain':'www.tencentwm.com'})
    public_mimes=['application/javascript','text/javascript','application/x-javascript','text/css',
        'image/png','image/jpeg','image/gif','image/webp','image/svg+xml','image/x-icon',
        'font/woff','font/woff2']
    resources=['script','stylesheet','image','font']
    for name,origin in [('static_cdn','https://img-cdn.tencentwm.com'),('static_source',ORIGIN)]:
        add(name,'/web/',resources,origin=origin,prefix=True,frames='any',cache_query=True,mime_types=public_mimes)
        add(name+'_version','/web/',resources,origin=origin,prefix=True,frames='any',
            query={'v':{'label':'公开资源固定版本','type':'choice','required':True,'choices':['1.0','2','20151206']}},mime_types=public_mimes)
    add('public_contact_image','/05f215aba4b2df004d7729cb8f2418d6.png',['image'],
        origin='https://res-cdn.tencentwm.com',frames='any',mime_types=['image/png'],max_bytes=512*1024)
    # Chromium distinguishes host-only www cookies from Domain=www cookies
    # exported as .www. Both belong to the same declared authenticated origin;
    # retain the original domain rather than rewriting cookie semantics.
    return {'rules':rules,'storage_origins':[ORIGIN],
        'cookie_domains':['www.tencentwm.com','.www.tencentwm.com','.tencentwm.com']}


PURPOSES={
    'account':'打开腾讯理财通官方资产页；用户只在独立窗口中手动扫码。',
    'login_frame':'在来源的同源子框架显示微信扫码页；不允许其他页面或顶层跳转。',
    'assets':'只读查询官方资产分类与基金明细，供页面渲染和独立金额核验。',
    'login_info':'只读查询当前网页登录状态；不向连接器返回 Cookie、原始接口或身份字段。',
    'profile':'只读加载资产页账户展示信息；昵称不会升级为稳定账户编号。',
    'total_profit':'只读加载来源页头累计收益，保持原始口径。',
    'daily_profit':'只读加载来源页头日期收益，不推算份额或成本。',
    'qr_image':'仅手动登录期间创建微信登录二维码；不执行交易或资产划转。',
    'qr_poll':'仅手动登录期间查询二维码状态；会话留在宿主独立浏览器中。',
}


def generate():
    (ROOT/'web-network.json').write_text(json.dumps(declaration(),ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':generate()

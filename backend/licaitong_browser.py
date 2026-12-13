"""Dedicated Edge contexts for LiCaiTong. Never attach to a personal profile.

The application, not an adapter, owns the login session. Browser storage is
returned in memory to the encrypted vault; no storage-state JSON/HAR is written.
"""
import time
from urllib.parse import urlsplit

from .source_errors import SyncError

ACCOUNT_URL = 'https://www.tencentwm.com/web/v3/account/account.shtml'
ASSET_PATH = '/fcgi/lct_qry_all_category_asset.fcgi'


class LoginRequired(SyncError):
    pass


# Only rendered account data, never hidden application objects or cookies.
READ_PAGE = r"""() => {
  const visible = el => !!el && el.getClientRects().length > 0 &&
    getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).display !== 'none';
  const links = Array.from(document.querySelectorAll('a')).filter(visible);
  const main = document.querySelector('.js-show-right-account-info');
  const totals = Array.from(document.querySelectorAll('.js-data-product_balance')).filter(visible);
  const root = document.querySelector('#my_fund_list');
  return {
    url: location.href,
    logged_in: links.some(el => el.innerText.trim() === '退出') &&
      !links.some(el => el.innerText.trim() === '登录'),
    login_required: links.some(el => el.innerText.trim() === '登录'),
    visible: visible(main) && visible(root),
    identity: document.querySelector('#account_info_wrap .name')?.innerText.trim() || '',
    total: totals.length === 1 ? totals[0].innerText.trim() : null,
    yesterday: document.querySelector('.js-data-html_yesterday_profit var')?.innerText.trim(),
    cumulative: document.querySelector('.js-data-html_sum_profit var')?.innerText.trim(),
    rows: root ? Array.from(root.querySelectorAll('.c-box')).filter(visible).map(el => ({
      section: el.parentElement.id,
      lines: el.innerText.split('\n').map(s => s.trim()).filter(Boolean)
    })) : []
  };
}"""


def allowed_request(url, method, resource_type, *, login):
    """Constrain automatic browsing to the audited asset page and its queries."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != 'https' or port not in (None, 443) or parsed.username or parsed.password:
        return False
    host, path = parsed.hostname, parsed.path
    if resource_type == 'document':
        return method == 'GET' and host == 'www.tencentwm.com' and path in (
            '/web/v3/account/account.shtml', '/web/v3/widgets/loginIframe/wx_login.shtml')
    if host not in ('www.tencentwm.com', 'img-cdn.tencentwm.com', 'res.wx.qq.com',
                    'qian.tenpay.com', 'pingjs.qq.com', 'open.weixin.qq.com'):
        return False
    if any(part in path.lower() for part in ('/order/', 'redem', 'withdraw', 'reserve_', 'purchase')):
        return False
    if method == 'GET' and resource_type in ('script', 'stylesheet', 'image', 'font'):
        return True
    if host != 'www.tencentwm.com':
        return False
    if path == ASSET_PATH:
        return method == 'POST'
    if path in ('/fbp/fund/v1/trpc.com.tencent.fit.fubillplat.query.vo.facade.FubillplatQueryVoService.QueryTotalAssetProfit',
                '/fbp/fund/v1/trpc.com.tencent.fit.fubillplat.query.vo.facade.FubillplatQueryVoService.QuerySpecialAccountDayProfit'):
        return method == 'POST'
    # Login QR creation/polling and view-only profile/config calls. All transaction
    # navigation is blocked, and this code never clicks any financial controls.
    leaf = path.rsplit('/', 1)[-1]
    return path.startswith('/app/v2.0/') and method in ('GET', 'POST') and (
        (login and leaf in ('pc_fund_qr_code_create.cgi', 'pc_fund_query_qr_code_state.cgi')) or
        leaf in ('wxh5_fund_my_info.cgi', 'pc_fund_login_info.cgi'))


def read_account(*, storage=None, login=False, cancel=None, progress=None):
    """One bounded browser operation; callable from a worker thread only."""
    try:
        from playwright.sync_api import sync_playwright, Error as BrowserError
    except ImportError:
        raise SyncError('缺少网页登录组件，请运行 setup.ps1 更新依赖。') from None
    from .licaitong_web import parse_page
    browser = None
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel='msedge', headless=not login,
                                                     timeout=20000)
                context = browser.new_context(storage_state=storage, accept_downloads=False,
                                              service_workers='block', locale='zh-CN')
                # HTTP routing does not cover WebSockets. The audited QR/asset
                # flow uses HTTP polling only. A route without connect_to_server
                # keeps the socket local and never forwards messages. Avoid a
                # synchronous close inside the callback (driver re-entry).
                context.route_web_socket('**/*', lambda socket: None)
                context.route('**/*', lambda route: route.continue_() if allowed_request(
                    route.request.url, route.request.method, route.request.resource_type,
                    login=login) else route.abort())
                page = context.new_page()
                # Read response metadata only: never persist the raw account response.
                evidence = {'asset_response': False}
                def navigated(frame):
                    if frame == page.main_frame:
                        evidence['asset_response'] = False
                page.on('framenavigated', navigated)
                def response_seen(response):
                    if (urlsplit(response.url).hostname == 'www.tencentwm.com' and
                            urlsplit(response.url).path == ASSET_PATH and response.status == 200):
                        evidence['asset_response'] = True
                page.on('response', response_seen)
                page.goto(ACCOUNT_URL, wait_until='domcontentloaded', timeout=30000)
                if progress:
                    progress('请在新打开的 Edge 窗口用微信扫码，登录后会自动生成预览。')
                deadline = time.monotonic() + (240 if login else 30)
                last_error = None
                while time.monotonic() < deadline:
                    if cancel is not None and cancel.is_set():
                        raise SyncError('网页登录已取消。')
                    try:
                        data = page.evaluate(READ_PAGE)
                    except BrowserError:
                        if page.is_closed():
                            raise
                        page.wait_for_timeout(500)
                        continue  # QR confirmation reloads the top-level document.
                    if data.get('login_required') and not login:
                        raise LoginRequired('理财通登录已失效，请重新扫码并核对持仓。上次数据已保留。')
                    if data['logged_in'] and evidence['asset_response']:
                        try:
                            parsed = parse_page(data)
                            # A second matching observation avoids saving half-rendered lists.
                            page.wait_for_timeout(500)
                            check = page.evaluate(READ_PAGE)
                            if data != check:
                                continue
                            return data, context.storage_state(), parsed
                        except SyncError as exc:
                            last_error = exc
                        except BrowserError:
                            if page.is_closed():
                                raise
                    page.wait_for_timeout(500)
                if last_error:
                    raise last_error
                raise SyncError('未在等待时间内读到完整资产，请完成扫码或稍后重试。原持仓保持不变。')
            finally:
                if browser:
                    browser.close()
    except SyncError:
        raise
    except Exception:
        # Playwright errors can contain request URLs, DOM snippets and session data.
        raise SyncError('理财通浏览器读取未完成。请确认已安装 Edge、网络正常且登录窗口未提前关闭。原持仓保持不变。') from None

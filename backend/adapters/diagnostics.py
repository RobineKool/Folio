"""Static host-owned API diagnostics; never echo remote messages or account fields."""

BYBIT_STAGES = {
    '/v5/user/query-api': '密钥身份预检',
    '/v5/asset/transfer/query-account-coins-balance': 'FUND 资金账户余额查询',
    '/v5/account/wallet-balance': 'UNIFIED 统一交易账户余额查询',
    '/v5/account/info': 'UNIFIED 账户模式核验',
    '/v5/position/list': '合约 / 期权持仓核验',
    '/v5/earn/position': 'Earn 理财持仓查询',
    '/v5/earn/product': '链上质押产品核验',
}

# https://bybit-exchange.github.io/docs/v5/error
BYBIT_ERRORS = {
    -1: '请求已过期，请检查电脑时间及代理延迟后重试。',
    10000: 'Bybit 服务超时，请稍后重试。',
    10001: '查询参数不被接口接受，请联系适配包开发者核对接口策略。',
    10002: '请求时间超出有效窗口，自动时间恢复未能完成；请同步 Windows 时间并检查代理延迟后重试，无需为此增加 API 权限。',
    10003: 'API Key 无效或与服务环境不匹配；此连接使用国际版主网，请核对密钥状态与所属环境。',
    10004: '签名校验失败，请核对 API Key 与 Secret 是否来自同一把系统生成的 HMAC 密钥。',
    10005: '该密钥没有当前查询接口的权限，请在 Bybit API 管理中核对相应读取范围，并保持 Read-Only（只读）。',
    10006: '请求过于频繁，请稍后重试。',
    10007: '身份认证失败，请核对密钥状态。',
    10008: '当前账户模式不支持此请求，请向 Bybit 核对账户支持范围。',
    10009: 'Bybit 对当前地区限制访问，请联系 Bybit 确认可用服务。',
    10010: '实际网络出口与密钥的 IP 白名单不匹配，请核对代理出口和已授权 IP。',
    10016: 'Bybit 服务暂时异常，请稍后重试。',
    10024: 'Bybit 的合规规则拒绝了请求，请联系 Bybit 核实。',
    -2015: 'API 密钥已过期，请在 Bybit API 管理中核对密钥状态。',
    33004: 'API 密钥已过期，请在 Bybit API 管理中核对密钥状态。',
}


def guard_failure(policy, operation, rule, actual):
    """Only host-owned labels for known enums; never echo arbitrary API data."""
    if not (policy.service == 'bybit.international.mainnet' and policy.origin == 'https://api.bybit.com'
            and policy.auth.kind == 'bybit_v5_hmac' and operation.path == '/v5/account/info'
            and rule.error == 'API_ACCOUNT_MODE'):
        return None
    if rule.path == 'result.unifiedMarginStatus':
        return '账户版本未通过核验；当前支持 UTA 2.0 / UTA 2.0 Pro，旧版或缺失的账户版本不能导入。'
    if rule.path == 'result.spotHedgingStatus':
        return ('账户已开启现货对冲，当前不支持此类余额。' if actual == 'ON' else
                '无法核实现货对冲是否关闭，暂不导入。')
    if rule.path == 'result.marginMode':
        mode = {'ISOLATED_MARGIN':'逐仓', 'REGULAR_MARGIN':'普通全仓', 'PORTFOLIO_MARGIN':'组合保证金'}.get(actual) if type(actual) is str else None
        return ('当前账户为'+mode+'模式，此版本接口策略尚不支持。' if mode else
                '账户保证金模式缺失或尚未识别，暂不导入。')
    return None


def assertion_failure(policy, operation, assertion, actual):
    suffix = '未导入，原持仓保留。'
    bybit = (policy.service == 'bybit.international.mainnet'
             and policy.origin == 'https://api.bybit.com'
             and policy.auth.kind == 'bybit_v5_hmac')
    if bybit:
        stage = BYBIT_STAGES.get(operation.path, '接口查询')
        if assertion.path == 'retCode' and type(assertion.equals) is int and assertion.equals == 0:
            if type(actual) is not int or not -99_999_999 <= actual <= 99_999_999:
                return f'API_BUSINESS：Bybit {stage}返回了无效的业务状态码。{suffix}'
            reason = BYBIT_ERRORS.get(actual, 'Bybit 拒绝了请求，请根据此返回码核对接口支持范围或联系 Bybit。')
            if actual == 10005 and operation.path == '/v5/asset/transfer/query-account-coins-balance':
                reason = ('密钥身份与只读校验已通过，但此密钥缺少资金账户余额查询权限。'
                          '请在 Bybit API 管理中核对 Wallet／资产相关读取范围，保持 Read-Only（只读）；不要切换为读写。')
            elif actual == 10005 and operation.path == '/v5/earn/position':
                reason = '所选理财范围需要 Earn 读取权限，请在 Bybit API 管理中补充该范围并保持 Read-Only；不要切换为读写。'
            elif actual == 10005 and operation.path in ('/v5/position/list','/v5/account/info','/v5/account/wallet-balance'):
                reason = '统一交易账户需余额以及合约、期权持仓读取权限，用于排除不支持的资产语义；请补充读取范围并保持 Read-Only。'
            return f'API_BUSINESS：Bybit {stage}失败（retCode={actual}）：{reason}{suffix}'
        return f'API_BUSINESS：Bybit {stage}的 {assertion.path} 不符合核验条件。{suffix}'
    return f'API_BUSINESS：{operation.method} {operation.path} 的 {assertion.path} 未通过核验。{suffix}'

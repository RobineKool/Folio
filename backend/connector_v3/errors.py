"""Host-controlled diagnostics: never expose guest text, responses or exceptions."""

MESSAGES = {
    'IMAP': 'IMAP 收件失败。请在投资资料邮箱中测试连接，检查授权、加密和代理设置。',
    'MANUAL_ONLY': '此桌面来源需要前台窗口，仅支持手动同步；不会在后台自动切换窗口。原持仓保留。',
    'PARTITION': '连接的持仓范围与已有配置冲突，请调整连接配置；原持仓保留。',
    'BASELINE': '请先确认此连接的完整持仓基线；基线缺失、过期或授权变化时停止重建，原持仓保留。',
    'HTTP': '无法在授权范围内完成安全 HTTPS 查询，请检查网络、代理或服务状态。原持仓保留。',
    'CREDENTIALS': '此连接缺少有效凭证，或凭证用途已变化，请在连接信息中重新填写并核对。原持仓保留。',
    'START_PAGE': '当前页面不符合本任务要求，请切换到指定起始页面后重试。原持仓保留。',
    'MAIL_SCAN_LIMIT': '近期收件箱超过 200 封邮件的邮件头检查上限。请使用专门的投资收件箱，或先手动导入结单；本次未导入，原持仓保留。',
    'DUPLICATE_CONNECTION': '此账户已有相同方式和重叠范围的连接，请返回选择已有连接继续配置；无需重复创建。',
    'MAIL_EMPTY': '收件箱中未找到符合发件人、主题和日期范围的附件。转发邮件请填写实际 From 发件人，核对主题，并确认原 PDF 作为附件保留。原持仓未改变。',
    'DESKTOP_WAITING': '目标软件未在前台、已最小化或 Windows 已锁屏；本次读取停止，原持仓保留。',
    'DESKTOP_TARGET': '未找到唯一匹配的目标软件窗口，请检查软件和登录状态。',
    'DESKTOP_CONTROL': '目标控件不唯一、已变化或不可用，请关闭弹窗并重新核对。',
    'CONFLICT': '配置或持仓已变化，请重新检查并核对。',
    'BUSY': '相关任务正在运行，请等待完成或先取消。',
    'NOT_FOUND': '连接、账户或适配包不存在。',
    'EXPIRED': '预览已过期，请重新检查。',
    'PACKAGE': '连接器结构、签名或内容校验失败。',
    'COMPATIBILITY': '此连接器需要尚未提供的主程序能力。',
    'AUTHORIZATION': '连接器授权、账户或执行范围不匹配。',
    'OPERATION': '连接器请求了未授权或无效的操作。',
    'UNAVAILABLE': '此连接器能力尚未启用。',
    'INPUT': '连接器输入无效或超过限制。',
    'OUTPUT': '连接器返回的内容无效或超过限制。',
    'WASM': '连接器计算失败或超过计算资源限制。',
    'TIMEOUT': '连接器运行超过时限，原持仓保留。',
    'CANCELLED': '连接器运行已取消，原持仓保留。',
    'LIMIT': '连接器运行超过操作或数据限制。',
    'EVIDENCE': '连接器缺少本次获取的核对依据。',
    'IDENTITY': '连接器未能核对账户身份。',
    'INCOMPLETE': '未能读取完整范围，原持仓保留。',
    'LOGIN_REQUIRED': '登录已失效，请重新登录并核对。',
    'SOURCE_CHANGED': '来源格式或内容发生变化，请检查适配包更新。',
    'TEST': '连接器合成样本未通过。',
}


DESKTOP_REASONS = {
    'selector_not_unique': '未找到唯一匹配的控件',
    'stale_handle': '读取后的控件引用已变化',
    'control_changed': '控件状态在操作前发生变化',
    'control_unavailable': '目标控件不可见或不可用',
    'ancestry_changed': '控件所在层级发生变化',
    'unexpected_window': '检测到额外子窗口',
    'wrapper_changed': '按钮包装的子节点发生变化',
    'wrapper_unsupported': '按钮包装包含不支持的节点',
    'invoke_unavailable': '目标控件未提供可用的操作接口',
    'provider_unavailable': '辅助功能提供程序暂不可用',
    'foreground_not_ready': '自动聚焦未完成，请手动切到目标软件后重试',
    'foreground_changed': '读取过程中目标软件失去前台状态',
}

DESKTOP_TREE_REASONS = {
    'document_not_ready': '目标软件的页面尚未加载完成，请保持窗口在前台，待页面显示完整后重试',
    'tree_repeated_node': '窗口读取树出现重复控件',
    'tree_depth_exceeded': '窗口读取树超过声明层级',
    'tree_incomplete': '窗口未返回完整且唯一的控件树',
}

DESKTOP_PROVIDER_STAGES = {
    'runtime_id': '读取控件标识',
    'children': '枚举子控件',
    'parent': '读取父控件',
    'metadata': '读取控件属性',
    'route': '读取页面路径',
    'default_action': '读取默认动作',
    'pattern': '取得操作接口',
    'invoke': '执行控件动作',
    'scroll': '滚动控件',
    'tree_control': '转换树节点',
    'scan': '扫描窗口',
    'verify': '重新核对控件',
    'bind': '绑定目标窗口',
}

DESKTOP_PROVIDER_FAULTS = {
    'element_unavailable': '控件已失效',
    'not_supported': '接口不受支持',
    'not_implemented': '接口未实现',
    'no_interface': '缺少接口',
    'call_rejected': '调用被拒绝',
    'call_later': '提供程序忙',
    'disconnected': '提供程序连接中断',
    'invalid_argument': '接口参数无效',
    'failed': '系统调用失败',
    'invalid_value': '控件返回值无效',
    'invalid_type': '控件返回类型无效',
    'missing_attribute': '控件接口属性缺失',
}


API_HTTP_REASONS = {
    'API_CREDENTIALS': '远程服务拒绝了当前 API 凭证（密钥无效、签名错误或已过期），请检查 API Key、Secret 及有效期',
    'API_PERMISSION': '当前 API 密钥缺少所选范围所需的只读权限，请核对向导第 2 步各范围权限说明并在平台 API 管理页补充只读权限后重试',
    'API_IP': '当前网络出口 IP 不在 API 密钥的白名单中，请检查本地代理出口或平台的 IP 白名单设置',
    'API_REGION': '当前网络出口地区受远程服务访问限制，请检查代理节点地区后重试',
    'API_COMPLIANCE': '远程服务因合规规则限制了本次访问，请确认账户状态或平台合规要求后重试',
    'API_RATE_LIMIT': '远程 API 请求过于频繁，请稍后重试',
    'API_TIMESTAMP': '请求时间戳与远程服务器偏差过大，请校准本机系统时间后重试',
    'API_READ_ONLY': '远程服务报告此 API 密钥并非只读密钥（Read-Only），出于安全限制已拒绝同步；请改用只读密钥',
    'API_ACCOUNT_MODE': '当前账户模式不符合所选同步范围的要求，请核对适配包提供的账户兼容说明',
}

HTTP_REASONS = {**{f'HTTP_{status}':f'服务返回 HTTP {status}' for status in (400,401,403,404,405,408,418,429,451,500,502,503,504)},
    'FAKE_IP':'本机 DNS 返回保留地址，使用 Clash TUN 时请在「连接设置 → 网络与代理」选择 TUN 兼容模式',
    'DNS_TIMEOUT':'查询 HTTPS DNS 超时，请检查 TUN 路由或本地代理',
    'DNS_CONNECT':'无法连接 HTTPS DNS 服务，请检查 TUN 路由或本地代理',
    'DNS':'域名解析失败','PROXY':'本地代理连接失败','TLS':'HTTPS 安全连接失败','TIMEOUT':'网络请求超时',
    **API_HTTP_REASONS}


class ConnectorError(ValueError):
    def __init__(self, code, *, start_page='', desktop_reason='', desktop_stage='', desktop_fault='', http_reason=''):
        self.code = code if code in MESSAGES else 'OUTPUT'
        self.http_reason=http_reason if self.code=='HTTP' and isinstance(http_reason,str) and http_reason in HTTP_REASONS else ''
        reason_labels=DESKTOP_TREE_REASONS if self.code=='INCOMPLETE' else DESKTOP_REASONS
        self.desktop_reason = desktop_reason if (self.code in ('DESKTOP_CONTROL','DESKTOP_WAITING','INCOMPLETE')
            and isinstance(desktop_reason,str) and desktop_reason in reason_labels) else ''
        provider=self.desktop_reason=='provider_unavailable'
        self.desktop_stage=desktop_stage if provider and isinstance(desktop_stage,str) and desktop_stage in DESKTOP_PROVIDER_STAGES else ''
        self.desktop_fault=desktop_fault if provider and isinstance(desktop_fault,str) and desktop_fault in DESKTOP_PROVIDER_FAULTS else ''
        message=MESSAGES[self.code]
        if self.http_reason:
            if self.http_reason in API_HTTP_REASONS:
                message='远程 API 拒绝了本次只读核对。原持仓保留。 原因：'+HTTP_REASONS[self.http_reason]+'。'
            else:
                message+=' 原因：'+HTTP_REASONS[self.http_reason]+'。'
        if self.code=='START_PAGE' and start_page:
            message=f'请先将目标软件切换到“{start_page}”页面，再运行此任务。原持仓保留。'
        if self.desktop_reason:message+=' 定位：'+reason_labels[self.desktop_reason]+'。'
        if self.desktop_stage:message+=' 环节：'+DESKTOP_PROVIDER_STAGES[self.desktop_stage]+'。'
        if self.desktop_fault:message+=' 类别：'+DESKTOP_PROVIDER_FAULTS[self.desktop_fault]+'。'
        super().__init__(f'CONNECTOR_{self.code}：{message}')

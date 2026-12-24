"""Host-derived permission summaries based on actual signed operation capabilities."""
from .authorization import method_operations
from .errors import ConnectorError
from .observation import observation_policy
from .position_quotes import operations as quote_operations


def _browser_origins(manifest, key):
    origins = []
    for method in manifest.methods.values():
        if key not in method.operations or not isinstance(method.browser, dict):
            continue
        rules = (method.browser.get('network') or {}).get('rules') or {}
        for rule in rules.values():
            origin = rule.get('origin') if isinstance(rule, dict) else None
            if origin and origin not in origins:
                origins.append(origin)
    return origins


def _usage(manifest, key):
    methods = [name for name, method in manifest.methods.items() if key in method.operations]
    in_quote = False
    in_non_quote = False
    absence_checks = []
    all_methods_used = bool(methods) and len(methods) == len(manifest.methods)
    all_scopes_used = all_methods_used
    for name in methods:
        method = manifest.methods[name]
        proof = method.proof or {}
        if proof.get('kind') == 'http_portfolio':
            q_ops = quote_operations(proof)
            if key in q_ops:
                in_quote = True
            else:
                in_non_quote = True
            scope_hits = 0
            for scope in method.scopes:
                try:
                    ops = method_operations(manifest, name, [scope])
                except ConnectorError:
                    ops = method.operations
                if key not in ops:
                    continue
                scope_hits += 1
                if key not in q_ops:
                    policy = observation_policy(method, [scope])
                    if key in policy:
                        absence_checks.append(not policy[key][1])
                    else:
                        absence_checks.append(False)
            if scope_hits < len(method.scopes):
                all_scopes_used = False
        else:
            in_non_quote = True
    is_quote_only = in_quote and not in_non_quote
    is_absence_only = bool(absence_checks) and all(absence_checks) and not is_quote_only
    return is_quote_only, is_absence_only, all_scopes_used


def describe_permissions(manifest):
    rows = []
    for key, op in manifest.operations.items():
        cap = op.capability
        spec = op.spec
        is_quote_only, is_absence_only, always_required = _usage(manifest, key)
        required = False if is_quote_only else always_required
        if is_quote_only:
            required_label = '可选（受来源报价开关控制）'
        elif always_required:
            required_label = '此方式必需'
        else:
            required_label = '按所选方式或范围启用'

        if cap == 'file.read_text':
            is_attachment = 'handle' in op.parameters
            category = 'mail_attachment' if is_attachment else 'local_file'
            label = '读取已匹配的邮件附件' if is_attachment else '读取本次选择的本地文件'
            reader = 'parser'
            recipient = '仅本机'
            retention = '仅本次核对期间使用；附件或文件密码仅留本机，不保存原文'
        elif cap == 'mail.attachments':
            category = 'mail_access'
            label = '只读访问投资资料邮箱'
            reader = 'host'
            recipient = '已配置的投资邮箱服务器'
            retention = '邮箱凭据由主程序加密保管；仅向解析器传递匹配附件的句柄与摘要'
        elif cap == 'desktop.read':
            target = spec.get('target') or {}
            category = 'desktop_read'
            label = '读取目标桌面窗口控件'
            reader = 'parser'
            recipient = f"本机窗口：{target.get('title', '')}（{target.get('executable', '')}）"
            retention = '跳过密码与可编辑输入框；仅本次核对期间使用，不保存界面原文'
        elif cap.startswith('desktop.'):
            target = spec.get('target') or {}
            category = 'desktop_action'
            label = {
                'desktop.navigate': '切换目标桌面页面',
                'desktop.scroll': '滚动目标桌面列表',
                'desktop.invoke': '操作目标桌面控件',
            }.get(cap, '受控桌面操作')
            reader = 'host'
            recipient = f"本机窗口：{target.get('title', '')}（{target.get('executable', '')}）"
            retention = '仅按白名单执行已勾选操作；不提供键盘输入或任意坐标点击'
        elif cap.startswith('browser.'):
            origins = _browser_origins(manifest, key)
            category = 'browser_web'
            label = {
                'browser.navigate': '打开独立浏览器声明页面',
                'browser.wait': '等待独立浏览器页面就绪',
                'browser.read': '读取独立浏览器声明区域',
                'browser.invoke': '触发独立浏览器声明控件',
                'browser.scroll': '滚动独立浏览器声明区域',
            }.get(cap, '独立浏览器网页操作')
            reader = 'parser' if cap == 'browser.read' else 'host'
            recipient = '、'.join(origins) if origins else '独立浏览器白名单域名'
            retention = '仅限独立沙箱浏览器白名单域名；Cookie 与会话仅留本机，不传给解析器'
        elif cap == 'http.request':
            origin = spec.get('origin', '')
            path = spec.get('path', '')
            verb = spec.get('method', 'GET')
            endpoint = f'{verb} {origin}{path}'
            ext_clock = (spec.get('auth') or {}).get('external_clock')
            if isinstance(ext_clock, dict) and ext_clock.get('path'):
                endpoint += f"（时钟校准：GET {origin}{ext_clock['path']}）"
            if is_quote_only:
                category = 'optional_quote'
                label = '可选来源报价查询'
                reader = 'host'
                recipient = endpoint
                retention = '仅在开启来源报价时由主程序按已核验代码查询；解析器不执行此请求'
            elif is_absence_only:
                category = 'remote_api_host_check'
                label = '远程只读 API（仅主程序空仓核验）'
                reader = 'host'
                recipient = endpoint
                retention = '凭据由主程序注入；主程序核验为零，不向解析器传递具体持仓明细'
            else:
                category = 'remote_api'
                label = '远程只读 API 请求'
                reader = 'parser'
                recipient = endpoint
                retention = '凭据由主程序加密保管并注入，不传给解析器；仅保存规范化持仓与来源摘要'
        elif cap == 'portfolio.baseline.read':
            category = 'local_baseline'
            label = '读取本机已确认持仓基线'
            reader = 'parser'
            recipient = '仅本机（用户已确认基线）'
            retention = '仅读取你已确认的基线数据；适配包不能自行创建或修改基线'
        elif cap.startswith('checkpoint.'):
            hours = round((spec.get('ttl_seconds') or 86400) / 3600)
            category = 'local_checkpoint'
            label = '读取本机加密游标' if cap == 'checkpoint.read' else '保存本机加密游标'
            reader = 'parser'
            recipient = '仅本机加密存储'
            retention = f'最长保留 {hours} 小时；不进入便携备份，不能替代持仓核验依据'
        else:
            category = 'other'
            label = cap
            reader = 'host'
            recipient = '受主程序约束'
            retention = '仅处理期间使用；保存规范化持仓与来源摘要'

        rows.append({
            'data': key,
            'category': category,
            'label': label,
            'reader': reader,
            'purpose': op.purpose,
            'required': required,
            'required_label': required_label,
            'recipient': recipient,
            'retention': retention,
            'capability': cap,
            'spec': spec,
        })
    return rows

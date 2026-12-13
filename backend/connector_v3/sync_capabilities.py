"""Read-only UI summaries of the host's supported financial proof formats.

This is not a permission, a new signed declaration, or a promise of a non-null
result. Never infer output fields from operation names, source text or guest data.
"""


def method_summary(manifest, method):
    summaries = {scope: {'scope': scope, 'label': manifest.scopes[scope].label,
        'cost': 'unknown', 'pnl': 'unknown', 'notes': []} for scope in method.scopes}

    def set_scope(scope, cost, pnl, *notes):
        if scope in summaries:
            summaries[scope].update(cost=cost, pnl=pnl, notes=list(notes))

    proof = method.proof or {}
    kind = proof.get('kind')
    if kind == 'desktop_positions':
        set_scope(proof.get('scope'), 'source', 'source',
            '成本按来源购买均价与数量计算；盈亏采用来源显示口径。')
    elif kind == 'desktop_balances':
        set_scope(proof.get('scope'), 'not_applicable', 'not_applicable', '现金余额不计算持仓成本或盈亏。')
    elif kind == 'browser_portfolio':
        groups = proof.get('groups', [])
        returns = sum(bool(group.get('returns')) for group in groups)
        pnl = 'source' if groups and returns == len(groups) else 'partial' if returns or proof.get('reported_totals') else 'none'
        set_scope(proof.get('scope'), 'none', pnl,
            '读取来源页面声明的收益项目；累计收益不等同于持仓浮盈，不能据此反推成本。' if pnl != 'none' else '此方式只读取市值，不提供成本或盈亏。')
    elif kind == 'http_portfolio':
        activity = proof.get('activity') or {}
        for scope, spec in proof.get('scopes', {}).items():
            cost = 'none'
            notes = ['此余额读取方式不提供来源成本或盈亏。']
            if scope in activity.get('scopes', []):
                cost = 'calculated' if (activity.get('costs') or {}).get('temporal') else 'activity'
                notes = ['提供交易与费用流水用于成本核对；缺少基线、费用或完整流水时，成本仍为未知。']
            if spec.get('positions'):
                cost = 'confirmed_baseline'
                notes = ['仅无后续成交的持仓可保留已确认基线成本；发生买卖后成本未知，不根据成交数量猜测成本。']
            set_scope(scope, cost, 'none', *notes)
    elif not proof:
        # File/mail proofs are attached to acquisition operations, not the method.
        candidates = {}
        for key in method.operations:
            op = manifest.operations[key]
            if op.capability != 'file.read_text':
                continue
            spec = op.spec.get('proof') or {}
            scope, file_kind = spec.get('scope'), spec.get('kind')
            if scope not in summaries:
                continue
            if file_kind == 'paged_portfolio':
                candidate = ('none', 'none', '资产证明提供份额与市值，不提供成本或盈亏。')
            elif file_kind == 'text_portfolio':
                candidate = ('activity' if spec.get('activity') else 'none', 'none',
                    '结单不直接提供持仓成本或盈亏；已声明的交易活动可用于后续成本核对。' if spec.get('activity') else '结单提供数量与市值，不提供持仓成本或盈亏。')
            else:
                # JSON statements can carry optional financial fields; absence of a
                # static field contract cannot be presented as guaranteed support.
                candidate = ('unknown', 'unknown', '此方式未明确保证成本与盈亏字段，以本次预览为准。')
            candidates.setdefault(scope, []).append(candidate)
        for scope, options in candidates.items():
            if all(option == options[0] for option in options):
                set_scope(scope, *options[0])
    return list(summaries.values())

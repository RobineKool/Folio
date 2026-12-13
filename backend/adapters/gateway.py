"""Execute fixed reviewed requests and produce proof independent of parser claims."""
import re
import time
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from . import network as transport
from .auth import signed_request
from .diagnostics import assertion_failure, guard_failure
from .imports_v2 import Acquisition
from .package import AdapterError, canonical, digest, read_json
from .policy_schema import validate
from .json_paths import path_value


def field(value, path):
    try:return path_value(value,path)
    except (KeyError,IndexError,TypeError,ValueError):
        raise AdapterError('API_FIELD：核验响应缺少必要字段。') from None


def check(value, assertion, code='API_BUSINESS', *, policy=None, operation=None):
    actual=field(value,assertion.path)
    if type(actual)!=type(assertion.equals) or actual!=assertion.equals:
        if policy is not None and operation is not None:
            raise AdapterError(assertion_failure(policy,operation,assertion,actual))
        if code=='API_READ_ONLY':
            raise AdapterError('API_READ_ONLY：密钥未通过只读校验，请使用 Read-Only 密钥；未查询余额，原持仓保留。')
        raise AdapterError(code+'：远程服务未通过核验条件，保留原持仓。')


def scalar(value):
    if type(value) not in (str,int,bool) or len(str(value))>500:
        raise AdapterError('API_FIELD：响应字段类型或长度异常。')
    return value


def number(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,35}(?:\.\d{1,35})?',value):
        raise AdapterError('API_DECIMAL：数量必须是非负十进制字符串。')
    result=Decimal(value)
    if len(result.as_tuple().digits)>35:
        raise AdapterError('API_DECIMAL：数值精度超出支持范围。')
    return result


def guard(value, rule, *, responses=None, policy=None, operation=None):
    if rule.when:
        # Execute/validate dependencies first. Missing metadata must never skip a guard.
        actual = field(responses or {}, rule.when.operation + '.metadata.' + rule.when.path)
        if not any(type(actual) is type(v) and actual == v for v in rule.when.values):
            return
    messages = {
        'API_ACCOUNT_MODE': '账户模式未通过此版本接口策略的核验。',
        'API_DEBT': '检测到借贷、利息或赠金，无法按普通现货余额导入。',
        'API_DERIVATIVES': '检测到合约、期权或保证金占用，当前仅支持无衍生品的现货账户。',
        'API_STAKING': '理财 / 链上质押存在冻结、处理中、LST 凭证或无法核验的产品；LST 请通过资金/交易账户中的凭证余额导入，避免重复计算本金。',
        'API_COVERAGE': '接口覆盖范围不完整或出现尚未核验的新类型。',
    }
    valid, actual = False, None
    try:
        actual = field(value, rule.path)
        if rule.kind == 'zero': valid = number(actual) == 0
        elif rule.kind == 'equal_decimal': valid = number(actual) == number(field(value, rule.other))
        elif rule.kind == 'one_of': valid = any(type(actual) is type(v) and actual == v for v in rule.values)
        elif rule.kind == 'length': valid = isinstance(actual, list) and len(actual) == rule.length
    except AdapterError:
        pass
    if not valid:
        if policy is not None and operation is not None:
            reason = guard_failure(policy, operation, rule, actual)
            if reason:raise AdapterError(rule.error+'：'+reason+' 原持仓保留。')
        raise AdapterError(rule.error+'：'+messages[rule.error]+' 原持仓保留。')


def selected_scopes(manifest, selected=None):
    available = set(manifest['scopes'])
    scopes = available if selected is None else set(selected)
    if not scopes or not scopes <= available or not manifest.get('selectable_scopes') and scopes != available:
        raise AdapterError('API_SCOPE：请选择包支持的非空同步范围。')
    return [s for s in manifest['scopes'] if s in scopes]


def required_operations(policy, scopes):
    required=set()
    def visit(name):
        if name in required:return
        required.add(name)
        for dependency,_ in policy.operations[name].dependencies():visit(dependency)
    for scope in scopes:
        for name in policy.scopes[scope].evidence:visit(name)
    return required


def allowed_operations(policy, manifest):
    if not set(manifest['scopes'])<=set(policy.scopes):
        raise AdapterError('API_SCOPE：包声明了未核验范围。')
    required=required_operations(policy, manifest['scopes'])
    if set(manifest['operations'])!=required or len(required)!=len(manifest['operations']):
        raise AdapterError('API_OPERATIONS：请求操作必须恰好覆盖已授权范围。')
    return required


def acquire(raw_policy, manifest, secret, parameters, *, network=None, scopes=None):
    policy=validate(raw_policy)
    available=allowed_operations(policy,manifest)
    selected=selected_scopes(manifest, scopes)
    required=required_operations(policy,selected)
    allowed_config={p.key for n in available for p in policy.operations[n].parameters.values() if p.source=='config'}
    if set(parameters)-allowed_config:
        raise AdapterError('API_PARAMETERS：包含策略未授权的参数。')
    deadline=time.monotonic()+policy.max_seconds
    responses={}
    # Query-local clock only: do not alter Windows time or share offsets between
    # accounts/hosts. A trusted HTTPS error response may recover ONE time failure.
    clock_reference=None
    time_retry_available=True
    bybit=(policy.service=='bybit.international.mainnet' and policy.origin=='https://api.bybit.com'
        and policy.auth.kind=='bybit_v5_hmac')
    def timestamp():
        if clock_reference is None:return int(time.time()*1000)
        server_time,received=clock_reference
        # Anchor at receipt, conservatively behind the server by return latency.
        # Monotonic time avoids another Windows clock change during this query.
        return server_time+int((time.monotonic()-received)*1000)
    def request(operation, params):
        nonlocal clock_reference,time_retry_available
        from .policy_schema import Auth
        auth=Auth(kind='none') if operation.public else policy.auth
        def sign():
            return signed_request(auth,{} if operation.public else secret,params,operation.encoding,timestamp())
        for attempt in range(2):
            if time.monotonic()>=deadline:raise AdapterError('API_TIMEOUT：查询超过时限。')
            # Validate credentials/encoding before any network activity. Bybit's
            # signed headers are regenerated after the transport resolves DNS.
            query,content,headers=sign()
            refresh={'refresh_headers':lambda:sign()[2]} if auth.kind=='bybit_v5_hmac' else {}
            data=transport.fetch(policy.origin+operation.path+('?' + query if query else ''),network=network,
                method=operation.method,headers=headers,content=content,limit=2*1024*1024,deadline=deadline,**refresh)
            if time.monotonic()>=deadline:raise AdapterError('API_TIMEOUT：查询超过时限。')
            try:value=read_json(data)
            except Exception:raise AdapterError('API_JSON：远程响应不是有效 JSON。') from None
            if (bybit and not operation.public and operation.method=='GET' and time_retry_available
                    and attempt==0 and isinstance(value,dict) and type(value.get('retCode')) is int
                    and value['retCode']==10002 and type(value.get('time')) is int
                    and 946684800000<=value['time']<=4102444800000):
                clock_reference=(value['time'],time.monotonic())
                time_retry_available=False
                continue
            break
        for assertion in operation.checks:check(value,assertion,policy=policy,operation=operation)
        for condition in operation.guards:guard(value, condition, responses=responses, policy=policy, operation=operation)
        return value

    preflight=policy.operations[policy.identity.operation]
    identity=request(preflight,dict(preflight.constants))
    check(identity,policy.identity.read_only,'API_READ_ONLY')
    subject=scalar(field(identity,policy.identity.subject))
    if type(subject) not in (str,int) or not str(subject):
        raise AdapterError('API_IDENTITY：缺少稳定账户身份。')
    subject=str(subject)
    # Do not keep raw identity data, including Bybit's apiKey field.
    del identity
    def execute(name):
        if name in responses:return
        rule=policy.operations[name]
        for dependency,_ in rule.dependencies():execute(dependency)
        params=dict(rule.constants)
        for param,spec in rule.parameters.items():
            if spec.source=='config':
                value=parameters.get(spec.key)
                if value not in spec.choices:raise AdapterError('API_PARAMETERS：配置不在核验枚举中。')
            elif spec.source=='response':
                execute(spec.operation)
                value=field(responses[spec.operation]['metadata'],spec.path)
            else:
                value=int(time.time()*1000)-(spec.lookback_days*86400000 if spec.source=='window_start_ms' else 0)
            scalar(value)
            if len(str(value))>spec.max_length:raise AdapterError('API_PARAMETERS：参数超长。')
            params[param]=value
        rows,metadata,visited=[],None,set()
        pagination=rule.pagination
        cursor,total=None,None
        for page in range(1,(pagination.max_pages if pagination else 1)+1):
            if pagination:
                if pagination.kind=='page':params[pagination.parameter]=page
                elif cursor is not None:params[pagination.parameter]=cursor
            raw=request(rule,params)
            if rule.subject_path and str(scalar(field(raw,rule.subject_path)))!=subject:
                raise AdapterError('API_IDENTITY：查询结果属于另一个账户。')
            meta={key:scalar(field(raw,path)) for key,path in rule.metadata.items()}
            if metadata is not None and meta!=metadata:raise AdapterError('API_PAGES：分页期间汇总或账户信息变化。')
            metadata=meta
            batch=field(raw,rule.rows) if rule.rows else []
            if not isinstance(batch,list) or len(rows)+len(batch)>rule.max_rows:
                raise AdapterError('API_ROWS：查询行数超出核验范围。')
            for row in batch:
                for condition in rule.row_guards:guard(row,condition,responses=responses,policy=policy,operation=rule)
            rows.extend({key:scalar(field(row,path)) for key,path in rule.fields.items()} for row in batch)
            done=not pagination
            if pagination and pagination.kind=='cursor':
                cursor=field(raw,pagination.next)
                done=cursor in ('',None)
                if not done:
                    if type(cursor)!=str or len(cursor)>500 or cursor in visited or not batch:
                        raise AdapterError('API_PAGES：游标异常或未完整获取。')
                    visited.add(cursor)
            elif pagination:
                expected=field(raw,pagination.total)
                if type(expected)!=int or expected<0 or len(rows)>expected or total is not None and expected!=total or not batch and len(rows)<expected:
                    raise AdapterError('API_PAGES：页数或总行数不完整。')
                total=expected;done=len(rows)==total
            if done:
                if not rows and rule.rows and not rule.empty_is_complete:
                    raise AdapterError('API_EMPTY：接口未提供明确空仓证据。')
                responses[name]={'rows':rows,'metadata':metadata,'pages':page,'complete':True}
                if len(canonical(responses))>8*1024*1024:
                    raise AdapterError('API_SIZE：完整查询结果过大，保留原持仓。')
                return
        raise AdapterError('API_PAGES：分页达到上限，保留原持仓。')
    for name in sorted(required):execute(name)
    if policy.repeat_inventory:
        first=responses
        responses={}
        for name in sorted(required):execute(name)
        # Ignore page boundaries/order, but not quantity or product/position identity changes.
        def state(items):
            return {name:{'metadata':v['metadata'],'rows':sorted(canonical(r).decode() for r in v['rows'])} for name,v in items.items()}
        if state(first)!=state(responses):
            raise AdapterError('API_CHANGED：查询期间余额或产品状态发生变化，请稍后重试；原持仓保留。')
    response_digests={s:digest(canonical({n:responses[n] for n in required_operations(policy,[s])})) for s in selected}
    scopes={}
    for scope_name in selected:
        scope=policy.scopes[scope_name];response=responses[scope.operation]
        inventory,values,seen={}, {},set()
        normalized=[]
        catalog={}
        if scope.catalog:
            for item in responses[scope.catalog.operation]['rows']:
                key=item[scope.catalog.key]
                if not isinstance(key,str) or not key or key in catalog:
                    raise AdapterError('API_COVERAGE：产品目录身份缺失或重复。')
                catalog[key]=item
        for row in response['rows']:
            symbol=row[scope.symbol]
            identity=tuple(row[k] for k in scope.unique) if scope.aggregate else (symbol,)
            if (not isinstance(symbol,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,40}',symbol) or identity in seen
                    or any(type(k)!=str or not k for k in identity)):
                raise AdapterError('API_ASSET：标的代码无效或重复。')
            seen.add(identity)
            quantity=number(row[scope.quantity])
            value=number(row[scope.value]) if scope.kind=='valued' else None
            if quantity==0:
                if value:raise AdapterError('API_TOTALS：零数量与来源市值不一致。')
                continue
            if scope.catalog:
                item=catalog.get(row[scope.catalog.row_key])
                if item is None:raise AdapterError('API_STAKING：未找到持仓对应的产品，不能核验是否与 LST 凭证重复；原持仓保留。')
                for condition in scope.catalog.guards:guard(item,condition)
                if item[scope.catalog.symbol] != symbol:
                    raise AdapterError('API_STAKING：产品币种与持仓不一致；原持仓保留。')
            key=(scope.market,scope.assets[symbol]) if symbol in scope.assets else (scope.unknown_market,symbol)
            if key in inventory and not scope.aggregate:raise AdapterError('API_ASSET：标的映射发生冲突。')
            with localcontext() as context:
                context.prec=80
                inventory[key]=number(format(inventory.get(key,Decimal(0))+quantity,'f'))
            if value is not None:values[key]=value
        for key,quantity in inventory.items():
            # This host-verified identity accompanies data; parser cannot broaden quote mappings.
            normalized.append({'market':key[0],'symbol':key[1],'quantity':str(quantity),'currency':scope.currency,
                'category':scope.category,**({'value':str(values[key])} if key in values else {})})
        proof={'operations':scope.evidence,'complete':True,'empty_confirmed':not inventory and rule_empty(policy,scope),
            'inventory':inventory,'kind':scope.kind,'currency':scope.currency,'category':scope.category,
            'response_digest':response_digests[scope_name],
            'quote_markets':[scope.market], 'warnings':scope.warnings}
        if scope.kind=='valued':
            total=number(response['metadata'][scope.total])
            with localcontext() as context:
                context.prec=80
                if sum(values.values(),Decimal(0))!=total:raise AdapterError('API_TOTALS：来源金额关系不一致。')
            proof.update(totals={scope.currency:total},values=values)
        # Namespace scoped metadata avoids mixing inventories that share an operation.
        scopes[scope_name]=proof
        response.setdefault('inventories',{})[scope_name]=normalized
    return Acquisition(responses,subject,policy.service,datetime.now(timezone.utc).isoformat(),raw_policy,scopes)


def rule_empty(policy, scope):
    return policy.operations[scope.operation].empty_is_complete

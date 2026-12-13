"""Bounded, data-only parser interface; the worker receives no vault or secrets."""
import csv
import io
import json
import multiprocessing
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from .package import AdapterError, canonical, read_json
from .schema import ImportBatch
from .json_paths import path_value
from .protocol import parse_result

MAX_INPUT = 12 * 1024 * 1024
MAX_OUTPUT = 2 * 1024 * 1024

# Parser output is untrusted. Map only known diagnostics; never echo arbitrary
# parser text, which could contain personal document fields or response data.
PARSER_ERRORS = {
    '身份或日期字段缺失/重复': '结单缺少唯一的账户或日期字段；请使用已支持的日结单，月结单暂不支持。',
    '不支持此市场或结单格式': '结单格式或市场不支持；当前盈立仅支持已验证的单一美元日结单。',
    '存在未支持资产': '结单包含尚未支持的资产类型，已停止导入，避免遗漏持仓。',
    '存在未识别持仓行': '部分持仓行未能完整识别，已保留上次持仓。',
    '持仓、现金或净资产不平': '结单金额核对未通过；请检查适配包更新，并核对持仓明细、舍入差额与净资产。',
    '股票明细与汇总不平': '股票明细与结单汇总不一致，或数量乘价格未对平；已停止导入。',
    '净资产汇总不平': '股票、现金及负债与结单净资产未对平；已停止导入。',
    '不支持负现金或负债格式': '该结单包含尚未支持的负现金或负债格式，请人工核对。',
}


def checked_parser_result(result, protocol):
    if isinstance(result, dict) and 'error' in result:
        error = result['error']
        raise AdapterError(PARSER_ERRORS.get(error, '适配包未能识别此文档或响应，请检查格式与适配包版本。')
                           if isinstance(error, str) else '适配包返回了无效的解析错误。')
    return parse_result(result, protocol)


def select(spec, source, fields=None):
    if not isinstance(spec, dict):
        return spec
    if 'literal' in spec:
        value = spec['literal']
    elif 'field' in spec:
        value = path_value(source, spec['field'])
    elif 'global' in spec:
        value = fields[spec['global']]
    elif 'regex' in spec:
        matches = list(re.finditer(spec['regex'], str(source), re.M))
        if len(matches) != 1:
            if not matches and 'default' in spec:
                return spec['default']
            raise AdapterError('字段缺失或不唯一。')
        value = matches[0].group(spec.get('group', 1))
    elif any(op in spec for op in ('multiply', 'add', 'subtract', 'divide')):
        op = next(op for op in ('multiply', 'add', 'subtract', 'divide') if op in spec)
        left, right = (Decimal(str(select(item, source, fields))) for item in spec[op])
        from decimal import localcontext
        with localcontext() as context:
            context.prec = 72
            value = {'multiply': lambda: left * right, 'add': lambda: left + right,
                     'subtract': lambda: left - right, 'divide': lambda: left / right}[op]()
        return str(value)
    else:
        raise AdapterError('不支持的规则操作。')
    kind = spec.get('type', 'string')
    if kind == 'decimal':
        value = Decimal(str(value).replace(',', '').strip())
        if not value.is_finite() or len(value.as_tuple().digits) > 35:
            raise AdapterError('数值无效。')
        return str(value)
    if kind == 'date':
        stamp = datetime.strptime(str(value), spec['format']) if 'format' in spec else datetime.fromisoformat(str(value))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=ZoneInfo(spec.get('timezone', 'Asia/Hong_Kong')))
        return stamp.isoformat()
    if kind in ('epoch_ms','epoch_s'):
        if isinstance(value,bool) or not str(value).isdecimal() or len(str(value))>16:
            raise AdapterError('RULE_DATE：时间戳无效。')
        return datetime.fromtimestamp(int(value)/(1000 if kind=='epoch_ms' else 1),timezone.utc).isoformat()
    if kind != 'string':
        raise AdapterError('字段转换类型无效。')
    value = str(value).strip()
    if spec.get('remove_spaces'):
        value = re.sub(r'\s+', '', value)
    if 'map' in spec:
        value = spec['map'].get(value, spec.get('default', value))
    return value


def parse_rules(rules, payload):
    if rules.get('version') == 2:
        return parse_rules_v2(rules,payload)
    if rules.get('version') != 1:
        raise AdapterError('未知规则协议。')
    mode = rules.get('format', 'text')
    text = unicodedata.normalize('NFKC', payload.get('text', '')).replace('\r', '')
    source = payload.get('responses', {}) if mode == 'json' else text
    for marker in rules.get('required', []):
        if marker not in text:
            raise AdapterError('文档格式与规则不匹配。')
    fields = {key: select(spec, source) for key, spec in rules['fields'].items()}
    table = rules['table']
    if mode == 'json':
        rows = path_value(source, table['path'])
    elif mode == 'csv':
        rows = list(csv.DictReader(io.StringIO(text), delimiter=table.get('delimiter', ',')))
    else:
        body = text
        if 'start' in table:
            markers = list(re.finditer(r'(?m)^[ \t]*' + re.escape(table['start']) + r'[ \t]*$', body))
            if len(markers) != 1:
                raise AdapterError('持仓区段起点不唯一。')
            body = body[markers[0].end():]
        if 'end' in table:
            markers = list(re.finditer(r'(?m)^[ \t]*' + re.escape(table['end']) + r'[ \t]*$', body))
            if len(markers) != 1:
                raise AdapterError('持仓区段不完整。')
            body = body[:markers[0].start()]
        rows = []
        for line in body.splitlines():
            line = line.strip()
            if not line or any(re.fullmatch(ignore, line) for ignore in table.get('ignore', [])):
                continue
            match = re.fullmatch(table['row'], line)
            if not match:
                raise AdapterError('存在未识别的持仓行，未覆盖当前持仓。')
            rows.append(match.groupdict())
    if not isinstance(rows, list) or len(rows) > 1000:
        raise AdapterError('持仓行数量无效。')
    holdings = [{key: select(spec, row, fields) for key, spec in rules['columns'].items()} for row in rows]
    totals = {currency: fields[key] for currency, key in rules['totals'].items()}
    return {'as_of': fields['as_of'], 'account_key': fields['account_key'], 'holdings': holdings,
            'totals': totals, 'liabilities': {c: fields[k] for c, k in rules.get('liabilities', {}).items()},
            'complete': True, 'empty_confirmed': bool(not rows and ((rules.get('empty_pattern') and re.search(rules['empty_pattern'], text)) or (mode == 'json' and rules.get('empty_field') and path_value(source, rules['empty_field']) is True))),
            'warnings': []}


def rule_assertions(assertions, source, fields):
    if not isinstance(assertions,list) or len(assertions)>30:
        raise AdapterError('RULE_ASSERT：断言数量无效。')
    for condition in assertions:
        if set(condition)!={'left','op','right'} or condition['op'] not in ('eq','ne','gt','ge'):
            raise AdapterError('RULE_ASSERT：仅支持有限比较。')
        left,right=select(condition['left'],source,fields),select(condition['right'],source,fields)
        op=condition['op']
        try:
            valid=left==right if op=='eq' else left!=right if op=='ne' else Decimal(left)>Decimal(right) if op=='gt' else Decimal(left)>=Decimal(right)
        except Exception:raise AdapterError('RULE_ASSERT：比较字段无效。') from None
        if not valid:raise AdapterError('RULE_ASSERT：样本不满足解析条件。')


def parse_rules_v2(rules,payload):
    if set(rules)-{'version','fields','assert','batches','selectable_scopes'} or not isinstance(rules.get('batches'),list) or not 1<=len(rules['batches'])<=10:
        raise AdapterError('RULE_SCHEMA：规则 2 结构无效。')
    fields={key:select(spec,payload) for key,spec in rules.get('fields',{}).items()}
    rule_assertions(rules.get('assert',[]),payload,fields)
    batches=[]
    for spec in rules['batches']:
        if rules.get('selectable_scopes'):
            if not isinstance(payload.get('selected_scopes'),list) or not payload['selected_scopes']:
                raise AdapterError('RULE_SCOPE：缺少主程序选择的范围。')
            if spec['scope'] not in payload['selected_scopes']:continue
        if set(spec)-{'scope','kind','evidence','table','columns','totals','row_assert','skip_zero','empty_field'}:
            raise AdapterError('RULE_SCHEMA：存在不支持的规则字段。')
        rows=path_value(payload,spec['table'])
        if not isinstance(rows,list) or len(rows)>1000:raise AdapterError('RULE_ROWS：持仓行数量无效。')
        holdings=[]
        for row in rows:
            rule_assertions(spec.get('row_assert',[]),row,fields)
            if spec.get('skip_zero'):
                value=Decimal(select(spec['skip_zero'],row,fields))
                if not value.is_finite() or value<0:raise AdapterError('RULE_QUANTITY：不支持的数量。')
                if value==0:continue
            holdings.append({key:select(value,row,fields) for key,value in spec['columns'].items()})
        batches.append({'scope':spec['scope'],'kind':spec['kind'],'as_of':fields['as_of'],
            'evidence':spec['evidence'],'holdings':holdings,
            'totals':{key:select(value,payload,fields) for key,value in spec.get('totals',{}).items()},
            'empty_confirmed':not holdings and bool(spec.get('empty_field')) and path_value(payload,spec['empty_field']) is True})
    return {'protocol_version':2,'batches':batches}


def parse_wasm(module_bytes, payload):
    import wasmtime
    config = wasmtime.Config()
    config.consume_fuel = True
    config.wasm_threads = False
    engine = wasmtime.Engine(config)
    module = wasmtime.Module(engine, module_bytes)
    if module.imports:
        raise AdapterError('解析器禁止导入系统或主程序接口。')
    store = wasmtime.Store(engine)
    store.set_limits(memory_size=128 * 1024 * 1024, instances=1, memories=1, tables=1, table_elements=10000)
    store.set_fuel(500_000_000)
    instance = wasmtime.Instance(store, module, [])
    exports = instance.exports(store)
    memory = exports['memory']
    raw = canonical(payload)
    pointer = exports['alloc'](store, len(raw))
    if pointer < 0 or pointer + len(raw) > memory.data_len(store):
        raise AdapterError('解析器输入地址无效。')
    memory.write(store, raw, pointer)
    packed = exports['parse'](store, pointer, len(raw)) & ((1 << 64) - 1)
    start, length = packed >> 32, packed & 0xffffffff
    if not 0 < length <= MAX_OUTPUT or start + length > memory.data_len(store):
        raise AdapterError('解析器输出大小或地址无效。')
    return read_json(bytes(memory.read(store, start, start + length)))


def _worker(pipe, parser, content, payload, pdf, password):
    try:
        from .limits import process_memory_limit
        memory_job = process_memory_limit()
        import logging
        logging.disable(logging.CRITICAL)
        # A bounded interpreter/VM is the security boundary; a subprocess alone is not.
        if pdf is not None:
            from pypdf import PdfReader
            if not pdf.startswith(b'%PDF') or len(pdf) > MAX_INPUT:
                raise AdapterError('请选择不超过 12 MB 的 PDF。')
            reader = PdfReader(io.BytesIO(pdf))
            if reader.is_encrypted and not reader.decrypt(password):
                raise AdapterError('PDF 密码不正确。')
            if not 1 <= len(reader.pages) <= 30:
                raise AdapterError('PDF 页数超出范围。')
            pages = [p.extract_text() or '' for p in reader.pages]
            if sum(map(len, pages)) > 1_000_000:
                raise AdapterError('PDF 文本过大。')
            payload = {**payload, 'pages': pages, 'text': '\n'.join(pages)}
        result = parse_rules(read_json(content), payload) if parser['kind'] == 'rules' else parse_wasm(content, payload)
        result = checked_parser_result(result, parser.get('protocol_version', 1)).model_dump(mode='json')
        raw = canonical({'result': result})
        if len(raw) > MAX_OUTPUT:
            raise AdapterError('解析结果过大。')
        pipe.send_bytes(raw)
    except Exception as exc:
        message = str(exc) if isinstance(exc, AdapterError) else '解析或金额校验失败，请核对格式、账户、日期与汇总。'
        pipe.send_bytes(canonical({'error': message}))
    finally:
        pipe.close()


def run_parser(package, payload, *, pdf=None, password='', timeout=25):
    payload = {**payload, 'adapter_id': package['manifest'].get('id', '')}
    if len(canonical(payload)) > MAX_INPUT or (pdf is not None and len(pdf) > MAX_INPUT):
        raise AdapterError('输入数据过大。')
    parser = {**package['manifest']['parser'], 'protocol_version': package['manifest'].get('protocol_version', 1)}
    ctx = multiprocessing.get_context('spawn')
    parent, child = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_worker, args=(child, parser, package['files'][parser['entry']], payload, pdf, password), daemon=True)
    process.start()
    child.close()
    try:
        if not parent.poll(timeout):
            raise AdapterError('解析超过时限，已保留当前持仓。')
        message = read_json(parent.recv_bytes(MAX_OUTPUT))
        if 'error' in message:
            raise AdapterError(message['error'])
        return parse_result(message['result'], parser['protocol_version'])
    except (EOFError, OSError):
        raise AdapterError('解析进程异常，已保留当前持仓。') from None
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
        process.join(timeout=3)


def test_package(package):
    successes=0
    for path in package['manifest']['tests']:
        test = read_json(package['files'][path])
        if test.get('expect_error') is True:
            try:run_parser(package,test['input'])
            except AdapterError:continue
            raise AdapterError('适配包反例样本意外通过。')
        result = run_parser(package, test['input']).model_dump(mode='json')
        expected = parse_result(test['expected'], package['manifest'].get('protocol_version', 1)).model_dump(mode='json')
        if result != expected:
            raise AdapterError('适配包样本与预期结果不一致。')
        successes+=1
    if not successes:
        raise AdapterError('适配包至少需要一个成功解析的合成样本。')

"""Public ECB reference rates, independent of account connectors."""
from decimal import Decimal
import xml.etree.ElementTree as ET

import httpx

from .models import now
from .source_errors import SyncError


def sync_fx(vault):
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            response = client.get('https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml')
            response.raise_for_status()
        if len(response.content) > 100_000 or b'<!DOCTYPE' in response.content:
            raise ValueError()
        root = ET.fromstring(response.content)
        rates, date = {}, None
        for node in root.iter():
            if 'time' in node.attrib:
                date = node.attrib['time']
            if 'currency' in node.attrib:
                rate = Decimal(node.attrib['rate'])
                if not rate.is_finite() or rate <= 0:
                    raise ValueError()
                rates[node.attrib['currency']] = str(rate)
        if not date or not all(k in rates for k in ('USD', 'CNY', 'HKD', 'SGD')):
            raise ValueError()
        vault.put('settings', 'fx', {'rates': rates, 'as_of': date, 'fetched_at': now(), 'source': 'ECB'})
        return '已更新 ECB 参考汇率，日期 ' + date
    except Exception:
        raise SyncError('无法获取 ECB 汇率，保留上次数据；可稍后重试。') from None

"""Known session reflections only. No real cookie, API key or browser state."""
import base64
import json
from urllib.parse import quote

import pytest

from backend.connector_v3.browser_secrets import SessionSecrets
from backend.connector_v3.errors import ConnectorError

SECRET='PRIVATE-SYNTHETIC/session+token='


def storage(value=SECRET):
    return {'cookies':[{'value':value}],'origins':[]}


@pytest.mark.parametrize('value',[SECRET,'asset '+SECRET,quote(SECRET,safe=''),quote(SECRET,safe='').lower().replace('private','PRIVATE').replace('synthetic','SYNTHETIC'),
    base64.b64encode(SECRET.encode()).decode(),base64.urlsafe_b64encode(SECRET.encode()).decode().rstrip('=')])
def test_raw_embedded_and_common_encoded_session_values_never_leave_guard(value):
    guard=SessionSecrets();guard.storage(storage())
    with pytest.raises(ConnectorError,match='SOURCE_CHANGED') as error:guard.check({'items':[{'name':value}]})
    assert SECRET not in str(error.value) and SECRET not in repr(guard)


def test_split_scalar_values_and_deleted_or_rotated_credentials_remain_protected():
    guard=SessionSecrets();guard.storage(storage())
    guard.storage({'cookies':[{'value':'ROTATED-SYNTHETIC'}],'origins':[]})
    guard.storage({'cookies':[],'origins':[]})
    with pytest.raises(ConnectorError):guard.check({'a':SECRET[:10],'b':SECRET[10:]})
    with pytest.raises(ConnectorError):guard.check({'old':SECRET})
    with pytest.raises(ConnectorError):guard.check({'new':'ROTATED-SYNTHETIC'})


def test_authorization_csrf_and_set_cookie_values_are_retained_without_headers_in_output():
    guard=SessionSecrets()
    guard.headers([('Authorization','Bearer '+SECRET),('X-CSRF','CSRF-SYNTHETIC-PRIVATE'),('Cookie','flag=1; session='+SECRET)],credential_headers=['X-CSRF'])
    guard.headers([('Set-Cookie','replacement=COOKIE-SYNTHETIC-PRIVATE; HttpOnly; Secure; SameSite=Lax')],response=True)
    for value in (SECRET,'CSRF-SYNTHETIC-PRIVATE','COOKIE-SYNTHETIC-PRIVATE'):
        with pytest.raises(ConnectorError):guard.check({'value':value})
    safe={'items':[{'amount':'12.30','name':'AAA','optional':None}],'performed':True}
    assert guard.check(safe)==safe
    with pytest.raises(ConnectorError):guard.check({'flag':'1'})


def test_local_storage_json_authentication_leaf_and_raw_value_are_protected_but_public_cache_is_not_reclassified():
    guard=SessionSecrets()
    value=json.dumps({'credentials':{'access_token':SECRET,'refreshToken':'REFRESH-SYNTHETIC-PRIVATE'},'cachedAsset':'AAA'})
    guard.storage({'cookies':[],'origins':[{'localStorage':[{'value':value}]}]})
    for reflected in (value,SECRET,'REFRESH-SYNTHETIC-PRIVATE'):
        with pytest.raises(ConnectorError):guard.check({'name':reflected})
    assert guard.check({'name':'AAA'})=={'name':'AAA'}


@pytest.mark.parametrize('bad',[{'cookies':[]}, {'cookies':[],'origins':[],'extra':'PRIVATE'},
    {'cookies':[{'value':SECRET}]*1001,'origins':[]}])
def test_malformed_or_excess_storage_has_only_fixed_errors(bad):
    with pytest.raises(ConnectorError) as error:SessionSecrets().storage(bad)
    assert SECRET not in str(error.value)


def test_secret_budget_and_close_prevent_unbounded_or_late_exports():
    guard=SessionSecrets()
    with pytest.raises(ConnectorError,match='LIMIT'):guard.protect('x'*65537)
    guard.protect(SECRET);guard.close()
    assert not guard._values and not guard._long and not guard._short
    with pytest.raises(ConnectorError,match='CANCELLED'):guard.check({'name':'AAA'})
    with pytest.raises(ConnectorError,match='CANCELLED'):guard.protect(SECRET)

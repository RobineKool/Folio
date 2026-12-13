"""Historical document ownership and mailbox fields, without source parsers."""
from .source_errors import CertificateError

MAIL_SOURCES = ('usmart_mail', 'licaitong_mail')
CONNECTION_FIELDS = ('username', 'host', 'mail_provider')


def certificate_accounts(vault):
    identities = {}
    for snap in vault.all('snapshot'):
        fingerprint = snap.get('summary', {}).get('account_fingerprint')
        if snap['source'] == 'licaitong' and snap['method'] == 'certificate' and fingerprint:
            identities.setdefault(snap['account'], set()).add(fingerprint)
    return sorted(account for account, fingerprints in identities.items() if len(fingerprints) == 1)


def check_certificate_account(vault, snap, require_known=False):
    if snap.source != 'licaitong' or snap.method != 'certificate':
        raise CertificateError('请使用腾讯理财通持有明细证明。')
    fingerprint = snap.summary.get('account_fingerprint')
    if not fingerprint:
        raise CertificateError('资产证明缺少账户核对信息。')
    matched = False
    for previous in vault.all('snapshot'):
        if previous['source'] != 'licaitong':
            continue
        old = previous.get('summary', {}).get('account_fingerprint')
        if not old:
            continue
        if previous['account'] == snap.account and old != fingerprint:
            raise CertificateError('这份证明属于另一个理财通账户，请使用不同的账户名称，避免覆盖。')
        if previous['account'] != snap.account and old == fingerprint:
            raise CertificateError('这份证明的账户已导入，请沿用已有的理财通账户名称，避免重复统计。')
        if previous['account'] == snap.account and old == fingerprint:
            matched = True
    if require_known and not matched:
        raise CertificateError('请先手动导入一份理财通资产证明以验证账户，再启用邮件导入。')

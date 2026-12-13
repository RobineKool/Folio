from ..connectors import sync_mail
from ..microsoft import MicrosoftAuth
from .legacy_mail import sync_microsoft
from .package import AdapterError


class MailHandler:
    def __init__(self, service, connection):
        self.service, self.connection = service, connection
        self.count = 0

    def begin(self, kind, fingerprint, checkpoint):
        self.service.vault.put('adapter_blocked', self.connection['id'], {'kind': kind, 'fingerprint': fingerprint, 'checkpoint': checkpoint})

    def finish(self):
        self.service.vault.delete('adapter_blocked', self.connection['id'])

    def parse(self, data, password):
        c = self.connection
        return self.service.parse(c['adapter_id'], c['account_id'], c['partition_id'], data, password,
                                  connection=c['id'], parameters=c['parameters'])

    def save(self, parsed):
        saved = self.service.save_parsed(parsed, automatic=True)
        self.count += int(not saved['duplicate'])
        return saved


def sync_adapter_mail(service, connection, secret):
    vault = service.vault
    shared = vault.get('config', 'usmart_mail', {})
    config = {k: shared.get(k, '') for k in ('username', 'host', 'mail_provider')}
    config.update(sender=connection['sender'], subject=connection['subject'], expected_account=connection['account_id'],
                  document_kind='adapter:' + connection['id'])
    credentials = {**vault.get('secret', 'mail', {}), 'pdf_password': secret.get('pdf_password', '')}
    handler = MailHandler(service, connection)
    try:
        if config['mail_provider'] == 'microsoft':
            sync_microsoft(vault, config, credentials, MicrosoftAuth(vault), handler=handler)
        else:
            sync_mail(vault, config, credentials, handler=handler)
    except Exception as exc:
        from ..connectors import SyncError
        if isinstance(exc, (AdapterError, SyncError)):
            raise AdapterError(str(exc)) from None
        raise
    return handler.count

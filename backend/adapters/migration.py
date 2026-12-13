"""Finish legacy metadata bookkeeping without requiring executable packages."""


def migrate_official(service):
    vault = service.vault
    if vault.get('meta', 'adapter_schema') == 1:
        return
    vault.migration_backup(3)
    # Identity records are handled separately. Merely opening history must work
    # even if bundled/installed files are absent, and grants no package authority.
    # Catalog, install and execution each retain their package verification.
    with vault.transaction():
        vault.put('meta', 'adapter_schema', 1)

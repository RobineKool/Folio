"""User-facing source read errors, independent of any platform parser."""


class SyncError(ValueError):
    pass


class StatementError(ValueError):
    pass


class CertificateError(StatementError):
    pass

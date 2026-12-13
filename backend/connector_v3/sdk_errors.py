"""Bounded developer diagnostics, without source values, paths or exception text."""
from .errors import ConnectorError, MESSAGES

STAGES = frozenset({'project_manifest','project_assets','project_target','project_stage',
    'project_write','project_publish','project_cleanup','replay_fixture','replay_run',
    'replay_expected','replay_compare'})
REASONS = frozenset({'input','io','target_exists','fixture','runtime','expected_error',
    'transcript','shape','result'})


def bounded(value, maximum):
    return value if type(value) is int and 0 <= value <= maximum else None


class SdkError(ConnectorError):
    def __init__(self, code, *, stage=None, reason=None, test_index=None, completed_operations=None,
                 runtime_code=None, errno=None, winerror=None, created=None, publish_attempts=None):
        super().__init__(code)
        self.stage = stage if isinstance(stage,str) and stage in STAGES else None
        self.reason = reason if isinstance(reason,str) and reason in REASONS else None
        self.test_index = bounded(test_index, 30)
        self.completed_operations = bounded(completed_operations, 1000)
        self.runtime_code = runtime_code if isinstance(runtime_code,str) and runtime_code in MESSAGES else None
        self.errno = bounded(errno, 65535)
        self.winerror = bounded(winerror, 65535)
        self.created = created if type(created) is bool else None
        self.publish_attempts = bounded(publish_attempts, 6)

    @property
    def diagnostic(self):
        return {name: value for name in ('stage','reason','test_index','completed_operations',
            'runtime_code','errno','winerror','created','publish_attempts') if (value := getattr(self,name)) is not None}

    def at_test(self, index):
        return SdkError(self.code, **{**self.diagnostic, 'test_index':index})

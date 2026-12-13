"""Capability boundary. Stage 1 provides an offline, non-committable simulator only."""
import copy
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .errors import ConnectorError
from .schema import Operation, configured, json_size


@dataclass(frozen=True)
class Observation:
    data: Any
    complete: bool = False
    empty: bool = False


class Broker(Protocol):
    capabilities: frozenset[str]
    simulation: bool

    def validate(self, operation: Operation) -> None: ...

    def execute(self, operation: Operation, arguments: dict, *, deadline: float, cancel) -> Observation: ...

    def close(self) -> None: ...


@dataclass
class Simulator:
    """Ordered transcript; never evaluates scripts, URLs or OS operations.

    Fixtures may contain operation parameters and returned observations, but never
    acquire credentials or run the application's live broker. A simulation result
    is explicitly marked and must never be accepted by a production commit API.
    """
    transcript: list[dict]
    capabilities: frozenset[str]
    simulation: bool = field(default=True, init=False)
    calls: list[dict] = field(default_factory=list, init=False)
    closed: bool = field(default=False, init=False)

    def validate(self, operation):
        if operation.capability not in self.capabilities:
            raise ConnectorError('UNAVAILABLE')

    def execute(self, operation, arguments, *, deadline, cancel):
        if cancel.is_set():
            raise ConnectorError('CANCELLED')
        if time.monotonic() >= deadline:
            raise ConnectorError('TIMEOUT')
        self.validate(operation)
        arguments = configured(operation.parameters, arguments)
        index = len(self.calls)
        if self.closed or index >= len(self.transcript):
            raise ConnectorError('TEST')
        expected = self.transcript[index]
        actual = {'capability':operation.capability,'spec':operation.spec,'arguments':arguments}
        if actual != expected.get('request'):
            raise ConnectorError('TEST')
        self.calls.append(copy.deepcopy(actual))
        value = copy.deepcopy(expected['response'])
        if set(value)-{'data','complete','empty'} or type(value.get('complete',False)) is not bool or type(value.get('empty',False)) is not bool:
            raise ConnectorError('TEST')
        json_size(value['data'])
        return Observation(**value)

    def close(self):
        self.closed = True

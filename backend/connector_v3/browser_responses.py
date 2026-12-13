"""Private document-local query completion; no response content or credentials."""
from urllib.parse import urlsplit

from .errors import ConnectorError

CAPABILITY='browser.responses.v1'


class DocumentResponses:
    def __init__(self):
        self.generation=0
        self.serial=0
        self.latest={}

    def navigate(self):
        self.generation+=1
        self.latest.clear()

    def started(self,rule):
        self.serial+=1
        ticket=(self.generation,self.serial)
        self.latest[rule]=(*ticket,False)
        return ticket

    def requested(self,policy,url):
        """Invalidate matching source query paths before awaiting a network slot.

        Matching does not authorize the request. Bad method/body/query fields
        must still revoke an older success, but can never finish this ticket.
        Only host-owned exact path rule names survive this call.
        """
        try:
            parsed=urlsplit(url)
            if parsed.scheme!='https' or parsed.port not in (None,443):return {}
            origin='https://'+(parsed.hostname or '')
        except ValueError:return {}
        return {name:self.started(name) for name,rule in policy.rules.items()
            if rule.origin==origin and not rule.prefix and rule.path==(parsed.path or '/')
            and rule.frames!='child' and set(rule.resources)&{'xhr','fetch'}}

    def finished(self,rule,ticket,*,successful):
        if self.generation==ticket[0] and self.latest.get(rule)==(*ticket,False):
            self.latest[rule]=(*ticket,successful)

    def require(self,rules):
        for rule in rules:
            value=self.latest.get(rule)
            if value is None or value[0]!=self.generation or value[2] is not True:
                raise ConnectorError('INCOMPLETE')

    def __repr__(self):return '<DocumentResponses>'

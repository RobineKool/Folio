"""Read only the bytes selected for this run; guests never receive filesystem paths."""
import csv
import io
from typing import Literal

from pydantic import Field, model_validator

from ..adapters.package import digest
from .broker import Observation
from .errors import ConnectorError
from .evidence import JsonStatementProof, statement
from .text_evidence import TextPortfolioProof
from .paged_evidence import PagedPortfolioProof,CAPABILITY as PAGED_PORTFOLIO
from .isolate import execute
from .schema import Strict, configured, json_size


class FileSpec(Strict):
    format: Literal['text','pdf','csv']
    max_bytes: int = Field(default=12*1024*1024,ge=1,le=12*1024*1024)
    proof: JsonStatementProof | TextPortfolioProof | PagedPortfolioProof | None = None

    @model_validator(mode='after')
    def valid(self):
        if isinstance(self.proof,PagedPortfolioProof) and self.format!='pdf':raise ValueError('Paged proof requires PDF pages')
        return self


def extract(data,format,password=''):
    if not isinstance(data,bytes) or not 0<len(data)<=12*1024*1024:
        raise ConnectorError('INPUT')
    if format=='pdf':
        from pypdf import PdfReader
        if not data.startswith(b'%PDF'):raise ConnectorError('INPUT')
        reader=PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(password):raise ConnectorError('INPUT')
        if not 1<=len(reader.pages)<=30:raise ConnectorError('LIMIT')
        pages=[page.extract_text() or '' for page in reader.pages]
        if sum(map(len,pages))>1_000_000:raise ConnectorError('LIMIT')
        return {'text':'\n'.join(pages),'pages':pages,'source_hash':digest(data)}
    text=data.decode('utf-8-sig')
    if len(text)>1_000_000:raise ConnectorError('LIMIT')
    result={'text':text,'source_hash':digest(data)}
    if format=='csv':
        reader=csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):raise ConnectorError('INPUT')
        rows=[]
        for row in reader:
            if len(rows)>=10000 or None in row or any(v is None for v in row.values()):raise ConnectorError('INPUT')
            rows.append(row)
        result['rows']=rows
    json_size(result)
    return result


class FileBroker:
    capabilities=frozenset({'file.read_text',PAGED_PORTFOLIO})
    simulation=False

    def __init__(self,data=None,password=''):
        self.data=data
        self.password=password
        self.closed=False

    def validate(self,operation):
        if operation.capability!='file.read_text' or set(operation.parameters)-{'handle'}:
            raise ConnectorError('UNAVAILABLE')
        if operation.parameters and operation.parameters['handle'].type!='string':raise ConnectorError('OPERATION')
        try:FileSpec.model_validate(operation.spec)
        except Exception:raise ConnectorError('OPERATION') from None

    def execute(self,operation,arguments,*,deadline,cancel):
        self.validate(operation)
        configured(operation.parameters,arguments)
        if arguments.get('handle') and not hasattr(self,'handles'):
            raise ConnectorError('AUTHORIZATION')
        spec=FileSpec.model_validate(operation.spec)
        if self.closed or self.data is None or len(self.data)>spec.max_bytes:
            raise ConnectorError('INPUT')
        data=execute('extract',{'data':self.data,'format':spec.format,'password':self.password},deadline=deadline,cancel=cancel)
        complete,empty=False,False
        if spec.proof:
            _,batch=statement(spec.proof.model_dump(),data,'pending',deadline=deadline,cancel=cancel)
            complete,empty=True,not batch.holdings
        return Observation(data,complete,empty)

    def close(self):
        self.data=None
        self.password=''
        self.closed=True

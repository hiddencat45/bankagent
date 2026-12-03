"""Authenticated import previews and versioned personal-statement operations."""
import base64
import binascii
from datetime import timedelta
from uuid import uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from bankagent.api.contracts import ApiError
from bankagent.agent.statement_tools import StatementTools
from bankagent.banking.statement_analysis import Filters, overview, analyze
from bankagent.banking.statement_files import parse_file
from bankagent.banking.statement_store import StatementLedger


class Upload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=11_000_000)


class Confirm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preview_id: str
    decisions: dict[str, str | None] = Field(default_factory=dict, max_length=20000)


class Correction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: str
    category: str
    merchant_rule: bool = False
    as_expense: bool | None = None
    expected_version: int | None = Field(default=None, ge=0, strict=True)


def install_statements(app, service, store):
    ledger = StatementLedger(store)
    domain = StatementTools(ledger, service.analysis_clock)
    service.runtime.statement_tools = domain
    service.statement_ledger = ledger
    if service.runtime.query_agent:
        service.runtime.query_agent.statement_tools = domain
        service.runtime.query_agent.tools.extend(domain.tools)
    previews = {}
    router = APIRouter(prefix='/bank/statements', tags=['个人账单'])

    def owner(request):
        return service.sessions.resolve(request.headers.get('authorization'))

    @router.post('/preview')
    def preview(request: Request, upload: Upload):
        current = owner(request)
        try:
            parsed = parse_file(upload.filename, base64.b64decode(upload.content_base64, validate=True))
            result = ledger.import_batch(current.user_id, current.account_id, parsed)
        except (ValueError, binascii.Error, UnicodeError):
            raise ApiError('STATEMENT_IMPORT_INVALID', '文件格式、日期或金额无法核实，请检查账单原始文件；本次未导入。', 400) from None
        now = service.clock()
        with service.lock:
            for key in list(previews):
                if previews[key]['expires'] <= now:
                    del previews[key]
            scoped = [key for key,p in previews.items() if p['owner'] == (current.user_id, current.account_id)]
            for key in scoped[:-3]:
                del previews[key]
            ident = 'preview-'+uuid4().hex
            previews[ident] = {'owner':(current.user_id, current.account_id), 'parsed':parsed, 'expires':now+timedelta(minutes=15)}
        dates = [r['occurred_at'][:10] for r in parsed['rows']]
        return {**result, 'preview_id':ident, 'records':len(parsed['rows']),
                'start':min(dates), 'end':max(dates), 'ignored':parsed['ignored'], 'source':parsed['source'],
                'unknown_category_count':sum(row['category']=='待确认' for row in parsed['rows'])}

    @router.post('/confirm')
    def confirm(request: Request, selection: Confirm):
        current = owner(request)
        with service.lock:
            pending = previews.get(selection.preview_id)
            if not pending or pending['owner'] != (current.user_id, current.account_id) or pending['expires'] <= service.clock():
                raise ApiError('STATEMENT_PREVIEW_EXPIRED', '导入预览已失效，请重新选择文件。', 409)
            try:
                result = ledger.import_batch(current.user_id, current.account_id, pending['parsed'], selection.decisions, confirm=True)
            except ValueError:
                raise ApiError('STATEMENT_IMPORT_CONFLICT', '流水编号或重复候选已变化，请重新预览并核对。', 409) from None
        return result

    @router.get('')
    def read_overview(request: Request):
        current = owner(request)
        return overview(*ledger.read(current.user_id, current.account_id))

    @router.post('/query')
    def query(request: Request, filters: Filters):
        current = owner(request)
        try:
            return analyze(*ledger.read(current.user_id, current.account_id), filters, service.analysis_clock().date())
        except ValueError:
            raise ApiError('STATEMENT_QUERY_INVALID', '请核对日期范围。', 400) from None

    @router.post('/category')
    def correct(request: Request, correction: Correction):
        current = owner(request)
        try:
            return ledger.correct(current.user_id, current.account_id, **correction.model_dump())
        except ValueError as exc:
            raise ApiError('STATEMENT_CORRECTION_INVALID', str(exc), 400) from None

    @router.delete('/batches/{batch_id}')
    def delete(request: Request, batch_id: str):
        current = owner(request)
        return ledger.delete_batch(current.user_id, current.account_id, batch_id)

    @router.delete('')
    def clear(request: Request):
        current = owner(request)
        with service.lock:
            result = ledger.clear(current.user_id, current.account_id)
            for key in list(previews):
                if previews[key]['owner'] == (current.user_id,current.account_id):
                    del previews[key]
            return result

    app.include_router(router)

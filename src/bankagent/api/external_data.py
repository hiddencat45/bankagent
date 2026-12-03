"""Account-scoped external statements and public disclosure queries."""
from datetime import date, timedelta, timezone
from typing import Annotated, Literal
from urllib.error import URLError

from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bankagent.api.contracts import ApiError
from bankagent.banking import external_data as feeds
from bankagent.banking.travel import Trip
from bankagent.banking.statement_import import StatementImport


class StatementQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: date
    end: date
    source: Literal['demo', 'imported', 'plaid-sandbox']
    currency: Literal['CNY', 'USD', 'EUR', 'GBP'] = 'CNY'
    category: str | None = Field(default=None, max_length=60)


class CatalogQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    keyword: str = Field(default='', max_length=60)
    page: int = Field(default=1, ge=1, le=1000)


class ProductQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(pattern=r'^[0-9A-Za-z]{4,32}$')


def demo_rows(today):
    """Six complete calendar months preceding the simulator's business month."""
    cursor = today.replace(day=1)
    rows = []
    for _ in range(6):
        end = cursor - timedelta(days=1)
        start = end.replace(day=1)
        for day in range(1, end.day + 1):
            booked = start.replace(day=day)
            entries = [('午餐', '餐饮', -(1400 + (day * 43 + start.month * 83) % 2000))]
            if day % 3 == 0:
                entries.append(('公共交通', '交通', -600))
            if day == 10:
                entries.append(('模拟雇主', '工资', 640000))
            if day == 15:
                entries.append(('住房租金', '居住', -165000))
            for merchant, category, amount in entries:
                rows.append(feeds.Statement(external_id=f'{booked}-{category}', booked_on=booked,
                            amount_minor=amount, currency='CNY', merchant=merchant, category=category))
        cursor = start
    return rows


def install_external(app, service, database_path):
    store = feeds.StatementStore(database_path)
    from bankagent.api.statements import install_statements
    install_statements(app, service, store)
    from bankagent.api.conversations import install_conversations
    install_conversations(app, service, store)
    router = APIRouter(tags=['课程外部数据'], dependencies=[Depends(HTTPBearer(auto_error=False))])

    def owner(request):
        return service.sessions.resolve(request.headers.get('authorization'))

    def read(name, args, current):
        try:
            if name == 'external_statements':
                query = StatementQuery.model_validate(args)
                return store.query(current.user_id, current.account_id, **query.model_dump())
            if name == 'external_catalog':
                return feeds.product_catalog(**CatalogQuery.model_validate(args).model_dump())
            if name == 'external_product':
                return feeds.product_disclosure(ProductQuery.model_validate(args).code)
            if name == 'external_deposit_rates' and not args:
                return feeds.deposit_rates()
        except ValidationError:
            raise ApiError('INVALID_REQUEST', '请检查日期、币种、来源或产品代码。', 400) from None
        except (URLError, OSError, ValueError, KeyError, TypeError):
            if name == 'external_statements':
                raise ApiError('INVALID_REQUEST', '请核对账单日期区间。', 400) from None
            raise ApiError('DISCLOSURE_UNAVAILABLE', '未取得可核实的官方披露，请检查产品代码或稍后重试。', 502) from None
        raise ApiError('INVALID_REQUEST', '不支持的查询参数。', 400)

    def budget_report(report):
        if report is None:
            return None
        today = service.clock().astimezone(timezone(timedelta(hours=8))).date().isoformat()
        future = [row for row in report['entries'] if row['date'] > today]
        return {**report, 'as_of':today, 'future_count':len(future),
                'available_change_minor':report['change_minor'] - sum(row['amount_minor'] for row in future)}

    @router.post('/bank/external/budget-statement')
    @router.post('/bank/external/travel', include_in_schema=False)
    def import_trip(request: Request, trip: Trip):
        current = owner(request)
        try:
            return budget_report(store.travel_snapshot(current.user_id, current.account_id, trip))
        except ValueError as exc:
            raise ApiError('INVALID_REQUEST', str(exc), 400) from None

    @router.post('/bank/external/budget-statement/import')
    def append_statement(request: Request, batch: StatementImport):
        current = owner(request)
        try:
            result = store.append_statement(current.user_id, current.account_id, batch)
            if 'report' in result:
                result['report'] = budget_report(result['report'])
            return result
        except ValueError as exc:
            raise ApiError('INVALID_REQUEST', str(exc), 400) from None

    @router.get('/bank/external/budget-statement')
    @router.get('/bank/external/travel', include_in_schema=False)
    def saved_trip(request: Request):
        current = owner(request)
        return budget_report(store.travel_snapshot(current.user_id, current.account_id))

    @router.put('/bank/external/statements')
    def import_snapshot(request: Request, records: list[feeds.Statement],
                        source: Literal['imported', 'plaid-sandbox'] = 'imported'):
        current = owner(request)
        if not 1 <= len(records) <= 10000:
            raise ApiError('INVALID_REQUEST', '每批快照接受 1 至 10000 条记录。', 400)
        try:
            return store.replace(current.user_id, current.account_id, source, records)
        except ValueError as exc:
            raise ApiError('INVALID_REQUEST', str(exc), 400) from None

    @router.post('/bank/external/statements/demo')
    def load_demo(request: Request):
        current = owner(request)
        rows = demo_rows(service.clock().date())
        result = store.replace(current.user_id, current.account_id, 'demo', rows)
        return {**result, 'start': str(min(r.booked_on for r in rows)),
                'end': str(max(r.booked_on for r in rows))}

    @router.get('/bank/external/statements')
    def statements(request: Request, query: Annotated[StatementQuery, Query()]):
        return read('external_statements', query.model_dump(), owner(request))

    @router.get('/bank/external/products')
    def catalog(request: Request, query: Annotated[CatalogQuery, Query()]):
        return read('external_catalog', query.model_dump(), owner(request))

    @router.get('/bank/external/products/{code}')
    def product(request: Request, code: str):
        return read('external_product', {'code': code}, owner(request))

    @router.get('/bank/external/deposit-rates')
    def rates(request: Request):
        return read('external_deposit_rates', {}, owner(request))

    app.include_router(router)
    agent = service.runtime.query_agent
    if agent is not None:
        agent.external_read = read
        for name, desc, schema in (
            ('external_statements', '按起止日期查询当前账户的外部分析账单。演示流水用demo，导入流水用imported，Plaid沙盒用plaid-sandbox。金额为最小货币单位；日期含两端。', StatementQuery.model_json_schema()),
            ('external_catalog', '按名称或代码检索交银理财官网产品，每页最多15款；查询单位净值用external_product。', CatalogQuery.model_json_schema()),
            ('external_product', '按交银份额代码查询发行方公开净值与披露日；只读。', ProductQuery.model_json_schema()),
            ('external_deposit_rates', '查询中国银行人民币活期及整存整取挂牌年利率（百分数），含公告日期。', {'type':'object','properties':{},'additionalProperties':False}),
        ):
            agent.tools.append({'type': 'function', 'function': {'name': name, 'description': desc, 'parameters': schema}})

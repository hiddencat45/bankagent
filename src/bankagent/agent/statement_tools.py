"""Read tools for the main Agent; trusted filters and observations stay local."""
from copy import deepcopy
from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from bankagent.banking.statement_analysis import Filters, analyze, overview, summary


class Query(Filters):
    inherit: bool = False


class Details(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_ids: list[str] = Field(min_length=1, max_length=50)


class StatementTools:
    def __init__(self, ledger, clock):
        self.ledger, self.clock, self.contexts = ledger, clock, {}
        schemas = (
            ('statement_overview', '读取当前用户导入账单的数据覆盖、记录数和数据版本。没有数据就请用户导入，不使用模拟银行流水替代。',
             {'type':'object', 'properties':{}, 'additionalProperties':False}),
            ('statement_query', '查询已导入微信、支付宝和标准账单。Python 精确统计消费、关联退款及现金流，返回分类图表和明细。'
             '追问inherit=true只传变化字段；categories=null清除分类。period支持全部、本月、上月、最近、近N天；'
             '明确起止日期用start/end（含两端），不能猜行程日期。city仅按账单明确地点筛选，缺证据返回needs_clarification。'
             '用户补充行程日期后清除city，说明只按该期间统计。明细分页用offset/limit。', Query.model_json_schema()),
            ('statement_details', '按查询返回的本地record_id查看分类和地点依据。不得填平台流水号，不得猜ID。', Details.model_json_schema()),
        )
        self.tools = [{'type':'function', 'function':{'name': n, 'description': d, 'parameters': s}} for n,d,s in schemas]

    def current(self, context, thread):
        self.contexts = {k:v for k,v in self.contexts.items() if v['expires'] > self.clock()}
        item = self.contexts.get((context.user_id, context.account_id, thread))
        return deepcopy(item['filters']) if item else None

    def run(self, name, args, context, thread):
        operation = name.upper()
        try:
            version, rows = self.ledger.read(context.user_id, context.account_id)
            if name == 'statement_overview':
                if args:
                    raise ValueError('概览不接受筛选参数')
                data = overview(version, rows)
            elif name == 'statement_query':
                parsed = Query.model_validate(args)
                filters = self.current(context, thread) if parsed.inherit else {}
                if parsed.inherit and filters is None:
                    raise ValueError('当前没有可沿用的账单范围，请先说明时间或查询全部账单')
                values = parsed.model_dump(exclude_unset=True, exclude={'inherit'})
                if 'period' in values and not {'start','end'} & values.keys():
                    filters = {k:v for k,v in filters.items() if k not in ('start', 'end')}
                filters = Filters.model_validate({**filters, **values})
                data = analyze(version, rows, filters, self.clock().date())
                self.contexts[(context.user_id, context.account_id, thread)] = {
                    'filters': filters.model_dump(mode='json'), 'expires': self.clock()+timedelta(minutes=30)}
            elif name == 'statement_details':
                from bankagent.banking.statements import public_row
                ids = Details.model_validate(args).record_ids
                selected = [r for r in rows if r['record_id'] in ids]
                if len(selected) != len(set(ids)):
                    raise ValueError('部分记录已删除或不属于当前账户，请重新查询')
                data = {'dataset_version': version, 'rows': [public_row(r) for r in selected],
                        'count': len(selected), 'scope_note':'分类依据来自原始字段、已确认规则或人工纠正；未自动推断城市'}
            else:
                raise ValueError('不支持的账单工具')
            return {'operation':operation, 'status':'COMPLETED', 'data':data, 'error_code':None}
        except (ValueError, ValidationError) as exc:
            text = '请核对查询字段和日期。' if isinstance(exc, ValidationError) else str(exc)
            return {'operation':operation, 'status':'REJECTED', 'data':{'message':text}, 'error_code':'STATEMENT_QUERY_INVALID'}

    def offline(self, message, context, thread):
        # Deliberately limited and explicitly labelled. Online uses tool selection.
        if message not in ('分析导入账单', '查看导入账单', '最近钱花在哪', '最近钱花在哪里了'):
            return None
        result = self.run('statement_query', {'period':'全部'}, context, thread)
        data = result['data']
        return {'operation':result['operation'], 'status':result['status'], 'result':result,
                'response':'离线演示：当前展示全部导入账单。\n'+summary(data)}

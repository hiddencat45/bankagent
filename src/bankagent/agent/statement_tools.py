"""Read tools for the main Agent; trusted filters and observations stay local."""
import re
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from bankagent.banking.statement_analysis import Filters, analyze, overview, summary
from bankagent.banking.statements import CATEGORIES, public_row


class Query(Filters):
    inherit: bool = False
    view: Literal['auto','summary','categories','trend','details'] = 'auto'
    metric: Literal['net_expense_minor','expense_minor','cash_change_minor','inflow_minor',
                    'outflow_minor','linked_refund_minor'] = 'net_expense_minor'


class Details(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_ids: list[str] = Field(min_length=1, max_length=50)


class CategoryProposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    record_id: str = Field(min_length=1, max_length=100)
    category: str
    merchant_rule: bool = False


class StatementTools:
    def __init__(self, ledger, clock):
        self.ledger, self.clock, self.contexts = ledger, clock, {}
        schemas = (
            ('statement_overview', '读取当前用户导入账单的数据覆盖、记录数和数据版本。没有数据就请用户导入，不使用模拟银行流水替代。',
             {'type':'object', 'properties':{}, 'additionalProperties':False}),
            ('statement_query', '查询已导入微信、支付宝和标准账单。Python 精确统计消费、关联退款及现金流。'
             '按用户问题选view：只问金额用summary，钱花在哪里或分类比较用categories，收支随时间变化用trend，查看交易明细用details；不确定用auto。'
             'view只控制展示，不改变统计；每次按当前问题选择，不沿用上次图表。trend是收支现金流，不是账户余额或可投资金额。'
             '只问金额时metric指定要回答的指标：净消费net_expense_minor、消费支出expense_minor、总流入inflow_minor、总流出outflow_minor、净流入cash_change_minor、关联退款linked_refund_minor。'
             '追问inherit=true只传变化字段；categories=null清除分类。period支持全部、本月、上月、最近、近N天；'
             '明确起止日期用start/end（含两端），不能猜行程日期。city仅按账单明确地点筛选，缺证据返回needs_clarification。'
             '仅在用户要求时排除分类；净消费已由Python区分资金移动，不要为了计算消费自行排除转账或收入。全部、不限制等表达要清除对应旧筛选条件。'
             '用户补充行程日期后清除city，说明只按该期间统计。'
             'keywords是最多12个同义或相关词，在商户/商品/分类中任一匹配；先用少量相关词检索，结果不足可更换词重查，不等于已核实用途。'
             'keywords=null清除词筛选；查询全部时同时清除旧商户和关键词。categories=[待确认]查询分类不明的记录。明细分页用offset/limit。', Query.model_json_schema()),
            ('statement_details', '按查询返回的本地record_id查看分类和地点依据。不得填平台流水号，不得猜ID。', Details.model_json_schema()),
            ('statement_category_proposal', '用户要求纠正分类或以后按商户分类时，先查询明确记录，再提出待本人确认的分类建议。'
             'record_id必须来自本轮或当前查询的明细；不要猜商户或记录。merchant_rule=true表示本人希望建立该商户后续分类规则。'
             '只生成确认卡，不保存分类；不能向用户声称已修改。用户点击确认后才保存。分类可选：'+ '、'.join(CATEGORIES),
             CategoryProposal.model_json_schema()),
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
                values = parsed.model_dump(exclude_unset=True, exclude={'inherit','view','metric'})
                if 'period' in values and not {'start','end'} & values.keys():
                    filters = {k:v for k,v in filters.items() if k not in ('start', 'end')}
                filters = Filters.model_validate({**filters, **values})
                data = analyze(version, rows, filters, self.clock().date())
                data['view'] = parsed.view
                data['metric'] = parsed.metric
                self.contexts[(context.user_id, context.account_id, thread)] = {
                    'filters': filters.model_dump(mode='json'), 'expires': self.clock()+timedelta(minutes=30)}
            elif name == 'statement_details':
                ids = Details.model_validate(args).record_ids
                selected = [r for r in rows if r['record_id'] in ids]
                if len(selected) != len(set(ids)):
                    raise ValueError('部分记录已删除或不属于当前账户，请重新查询')
                data = {'dataset_version': version, 'rows': [public_row(r) for r in selected],
                        'count': len(selected), 'scope_note':'分类依据来自原始字段、已确认规则或人工纠正；未自动推断城市'}
            elif name == 'statement_category_proposal':
                proposal = CategoryProposal.model_validate(args)
                if proposal.category not in CATEGORIES:
                    raise ValueError('请选择支持的分类：'+'、'.join(CATEGORIES))
                row = next((r for r in rows if r['record_id']==proposal.record_id), None)
                if row is None:
                    raise ValueError('记录已删除或不属于当前账户，请重新查询')
                if proposal.merchant_rule and (not row['merchant'].strip() or row['kind'] not in ('EXPENSE','REFUND')):
                    raise ValueError('这条记录没有可用于消费分类的商户；转账用途请到账单页单独核对')
                subject = public_row(row)
                data = {'dataset_version':version, 'category_proposal':{
                        **proposal.model_dump(), 'expected_version':version},
                        'subject': subject, 'count':1,
                        'message':f"分类建议：将「{subject['merchant'] or subject['description']}」归为{proposal.category}。"
                                  + ('同时保存商户规则，应用于该商户未人工纠正的记录及后续导入。' if proposal.merchant_rule else '只修改这笔记录。')
                                  + ('转账仍按资金移动处理，不因此计入消费。' if row['kind']=='TRANSFER' else '')
                                  + '请核对后点击「确认分类」，当前尚未保存。'}
            else:
                raise ValueError('不支持的账单工具')
            return {'operation':operation, 'status':'COMPLETED', 'data':data, 'error_code':None}
        except (ValueError, ValidationError) as exc:
            text = '请核对查询字段和日期。' if isinstance(exc, ValidationError) else str(exc)
            return {'operation':operation, 'status':'REJECTED', 'data':{'message':text}, 'error_code':'STATEMENT_QUERY_INVALID'}

    def offline(self, message, context, thread):
        # Deliberately limited and explicitly labelled. Online uses tool selection.
        query = message.strip().rstrip('？?。')
        weekly = re.fullmatch(r'(?:本周|这周)(?:的)?(?:钱|消费|支出)?(?:主要)?花在(?:哪里|哪儿|哪)(?:了)?', query)
        if not weekly and query not in ('分析导入账单', '查看导入账单', '最近钱花在哪', '最近钱花在哪里了'):
            return None
        params = {'period':'全部'}
        if weekly:
            today = self.clock().date()
            params = {'period':'本周', 'start':(today-timedelta(days=today.weekday())).isoformat(),
                      'end':today.isoformat(), 'view':'categories'}
        result = self.run('statement_query', params, context, thread)
        data = result['data']
        leading = next((row['category'] for row in data.get('by_category', []) if row['amount_minor'] > 0), None)
        text = ('这份账单的支出主要在'+leading+'。' if leading else
                '当前范围没有可归入消费的支出，可以查看明细核对。')
        groups = data.get('by_category') or []
        if weekly and leading and data.get('net_expense_minor',0) > 0 and all(r['amount_minor'] >= 0 for r in groups):
            largest = max(groups,key=lambda row:row['amount_minor'])
            share = Decimal(largest['amount_minor'])*100 / data['net_expense_minor']
            text = f"{largest['category']}占本周净消费的 {share:.1f}%。"
        return {'operation':result['operation'], 'status':result['status'], 'result':result,
                'response':text if result['status']=='COMPLETED' else summary(data)}

"""Main-Agent wealth tools. Candidates are validated; facts come from Python."""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from bankagent.agent import wealth_interview, wealth_plans, wealth_request
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import contract_for, lookup_terms, retrieve_passages
from bankagent.banking.wealth_reserve import yuan


class ProductQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    product_code: str = Field(min_length=1, max_length=40)
    channel: str | None = Field(default=None, max_length=80)
    question: str = Field(min_length=1, max_length=500)


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    action: Literal['compare', 'new', 'trial', 'adopt', 'current', 'previous', 'cancel_trial'] = 'compare'
    plan_id: str | None = Field(default=None, pattern=r'^P[1-9][0-9]*$')
    answers: dict[str, str] = Field(default_factory=dict)
    use_statement_reference: bool = False
    deadline_shift_days: int | None = Field(default=None, ge=-3650, le=3650)


DESCRIPTION = '''按一笔独立资金计划比较公开产品，不保存银行问卷，不下单。
answers只提取用户本轮明确回答；budget为元数字字符串，need_on为YYYY-MM-DD，fund_purpose为用途；
其他字段和枚举与update_wealth_needs相同。金额由本人确认，不从账单净流入推断可投资额。
相对当前已确认方案提前/推迟N天用deadline_shift_days（提前为负数），具体新日期由Python计算，不自行填写计算后的need_on。
日常按计划挑选使用此工具；只有明确要求保存账户问卷才用update_wealth_needs。
action=compare创建或继续本次计划；new另建一笔；trial假设调整；adopt明确采用已有试算；
current/previous查看方案；cancel_trial放弃试算。假设不能覆盖当前方案。
use_statement_reference=true只读取当前账单查询范围的现金流作为参考，不据此决定金额或风险。
不要猜日期、风险回答和产品事实。服务端会问缺项或金额确认；只补问返回的问题。'''


TOOLS = [{'type': 'function', 'function': {'name': name, 'description': desc,
          'parameters': schema.model_json_schema()}} for name, desc, schema in (
    ('wealth_product_terms', '核对明确产品份额与渠道的条款；无需完整问卷。代码来自产品库或用户指定，不猜渠道。', ProductQuestion),
    ('wealth_plan', DESCRIPTION, PlanRequest),
)]
TOOLS[1]['function']['parameters']['properties']['answers'] = {
    **deepcopy(wealth_interview.SCHEMA['answers']),
    'properties': {**deepcopy(wealth_interview.SCHEMA['answers']['properties']),
                   'fund_purpose': {'type': 'string', 'maxLength': 80}},
    'description': 'answers仅提取'+wealth_interview.DESCRIPTION.split('answers仅提取',1)[1].split('未提供的字段',1)[0],
}


def reply(reference, text, *, status='NEEDS_CLARIFICATION', data=None, operation='WEALTH_PLAN'):
    ident = (reference.get('tool_draft') or {}).get('plan_id')
    if ident and operation == 'WEALTH_PLAN':
        purpose = reference['tool_draft']['terms'].get('fund_purpose') or '未指定用途'
        text = f'资金计划 {ident}（{purpose}）· 待确认条件\n'+text
    result = {'operation': operation, 'status': status, 'data': {'explanation': text,
              **({'draft_plan_id': ident} if ident else {}), **(data or {})}, 'error_code': None}
    return {'status': status, 'intent': 'WEALTH_EXPLANATION', 'operation': operation,
            'wealth_reference': reference, 'result': result, 'response': text}


def context_view(reference):
    """Only conversational conditions, never owner identity or bank balances."""
    return {k: deepcopy(reference[k]) for k in ('active_plan', 'plan_mode', 'tool_draft', 'product_focus') if k in reference} | {
        'draft_plans': {key: deepcopy(value['terms']) for key, value in reference.get('draft_plans', {}).items()},
        'plans': {key: {label: value.get('spending_request', {}) for label, value in plan.items()
                        if label in ('current', 'trial', 'previous')} for key, plan in reference.get('plans', {}).items()}}


def comparison_receipt(receipt, day):
    """Personal analysis uses today's date, never an advanced/backdated demo clock."""
    receipt = deepcopy(receipt)
    if receipt['status'] == 'COMPLETED':
        data = receipt['data']
        data['day'] = day.isoformat()
        profile = data.get('profile')
        data['profile_valid'] = bool(profile and profile['expires_on'] >= day.isoformat())
    return receipt


def model_observation(value):
    """Keep chart snapshots in UI receipts without repeating them in model context."""
    if isinstance(value, dict):
        return {key: model_observation(item) for key, item in value.items()
                if key not in ('timeline', 'comparison_metrics')}
    if isinstance(value, list):
        return [model_observation(item) for item in value]
    return value


class WealthTools:
    def __init__(self, clock):
        self.clock = clock

    def guard_statement_change(self, outcome, previous, message, context, thread, statements):
        cash = previous.get('statement_reference')
        result = (outcome or {}).get('result') or {}
        if not cash or not statements or result.get('operation') != 'RECOMMEND_WEALTH':
            return outcome
        version, _ = statements.ledger.read(context.user_id, context.account_id)
        if version == cash['dataset_version']:
            return outcome
        proposed = outcome['wealth_reference']
        ref = deepcopy(previous)
        ref['tool_draft'] = {'terms': proposed['spending_request'], 'mode': proposed.get('plan_mode', 'current'),
                             'statement_reference': cash}
        return self.compare(PlanRequest(), ref, [context.user_id, context.account_id], result,
                            self.clock().date(), message, context, thread, statements)

    def run(self, name, args, context, thread, reference, message, statement_tools=None):
        from bankagent.banking import bank_backend
        owner = [context.user_id, context.account_id]
        ref = deepcopy(reference) if reference.get('owner') == owner else {'owner': owner}
        backend = bank_backend._configured()
        day = lambda: self.clock().date()
        read = lambda: comparison_receipt(backend.query_wealth(context=context, recommend=True), day())
        clock = lambda: self.clock().time()
        try:
            if name == 'wealth_product_terms':
                request = ProductQuestion.model_validate(args)
                product = PRODUCT_BY_CODE.get(request.product_code)
                if not product:
                    raise ValueError('本地产品库未找到这份产品代码，请核对具体销售份额。')
                contract = contract_for(product)
                if not contract or request.channel and request.channel != contract['channel']:
                    raise ValueError('缺少该份额与渠道的已核验条款，不能套用其他产品或渠道。')
                passages = retrieve_passages(product, request.question, ('application', 'cash'))
                text = lookup_terms(product, request.question) + '\n' + contract['source']
                return reply({**ref, 'product_focus': product['code']}, text, status='COMPLETED', operation='WEALTH_TERMS', data={
                    'product_code': product['code'], 'channel': contract['channel'], 'version': contract['version'],
                    'source': contract['source'], 'passages': passages})
            request = PlanRequest.model_validate(args)
            if request.plan_id:
                if request.plan_id not in ref.get('plans', {}) and request.plan_id not in ref.get('draft_plans', {}):
                    raise ValueError('该资金计划不存在，请核对计划编号。')
                if request.plan_id != ref.get('active_plan'):
                    snapshot = ref.get('plans', {}).get(request.plan_id, {}).get('current', {})
                    drafts = ref.get('draft_plans', {})
                    purpose = (drafts.get(request.plan_id, {}).get('terms') or snapshot.get('spending_request') or {}).get('fund_purpose')
                    if not re.search(r'(?<![A-Za-z0-9])'+re.escape(request.plan_id)+r'(?![0-9])', message) and not (purpose and purpose in message):
                        raise ValueError('当前计划未改变。切换时请明确计划编号或用途，再核对该计划金额。')
                    ref = {**deepcopy(snapshot), 'owner': owner, 'plans': ref.get('plans', {}),
                           'draft_plans': drafts, 'active_plan': request.plan_id}
                    if request.plan_id in drafts:
                        ref['tool_draft'] = deepcopy(drafts[request.plan_id])
            key = ref.get('active_plan')
            plan = ref.get('plans', {}).get(key, {})
            if request.action in ('adopt', 'current', 'previous', 'cancel_trial'):
                if request.answers or request.use_statement_reference or request.deadline_shift_days is not None:
                    raise ValueError('查看或采用方案不能同时修改条件；修改条件请先试算。')
                phrase = {'adopt': '采用试算方案', 'current': '当前方案', 'previous': '上一方案', 'cancel_trial': '取消试算'}[request.action]
                if request.action == 'adopt':
                    original = message.strip(' 。！!')
                    if wealth_plans._ADOPT.fullmatch(original):
                        phrase = original
                    elif original not in ('就用这个方案', '确认用试算方案'):
                        return reply(ref, '当前方案未改变。确认采用试算后，才更新当前方案。')
                if not plan.get('current') or request.action == 'adopt' and not plan.get('trial'):
                    raise ValueError('尚无可查看或采用的对应方案。')
                outcome = wealth_plans.handle(phrase, ref, owner, read, day, clock, wealth_request._handle)
                outcome = self.guard_statement_change(outcome, ref, message, context, thread, statement_tools)
                outcome = wealth_plans.with_public_plan(outcome)
                if outcome is not None and not outcome.get('result'):
                    outcome = reply(outcome.get('wealth_reference', ref), outcome['response'], status=outcome['status'])
                return wealth_plans.with_public_plan(outcome)
            return self.compare(request, ref, owner, read(), day(), message, context, thread, statement_tools)
        except (ValueError, TypeError, ValidationError) as exc:
            text = '请核对金额、日期和需求字段；原方案未改变。' if isinstance(exc, ValidationError) else str(exc)
            return reply(ref, text)

    def compare(self, request, ref, owner, receipt, day, message, context, thread, statements):
        if receipt['status'] != 'COMPLETED' or day is None:
            return reply(ref, '当前账户无法读取产品比较。', status='REJECTED')
        plans = ref.get('plans', {})
        drafts = deepcopy(ref.get('draft_plans', {}))
        key = ref.get('active_plan')
        plan = plans.get(key, {})
        pending = ref.get('tool_draft', {})
        if request.action == 'new':
            key, plan, pending = None, {}, {}
            ref = {'owner': owner, 'plans': plans}
        if key is None:
            key = wealth_plans.next_plan_id(plans, drafts)
        ref.update(active_plan=key, draft_plans=drafts)
        current = plan.get('current')
        mode = 'trial' if request.action == 'trial' else pending.get('mode', 'current')
        if current and re.search(r'如果|假如|假设|要是|试算|先看看', message):
            mode = 'trial'
        if mode == 'trial' and not current:
            return reply(ref, '请先建立这笔资金的当前方案，再比较调整条件。')
        terms = deepcopy(pending.get('terms') or ref.get('spending_request') or (current or {}).get('spending_request') or {})
        profile = receipt['data'].get('profile') if receipt['data'].get('profile_valid') else None
        draft = {k: str(v) for k, v in terms.items() if k in wealth_interview.FIELDS}
        if 'budget_minor' in terms:
            draft['budget'] = str(Decimal(terms['budget_minor'])/100)
        elif profile:
            # Reuse prior risk answers, never another allocation's amount or date.
            draft = {k: v for k, v in wealth_interview.seed(profile).items()
                     if k not in ('budget', 'need_on', 'horizon_days', 'liquidity', 'early_redemption')}
        patch = dict(request.answers)
        shift = request.deadline_shift_days
        relative = re.search(r'(提前|推迟|延后)([0-9零〇一二两三四五六七八九十百]+)天', message)
        if relative:
            stated = wealth_request._integer(relative[2]) * (-1 if relative[1]=='提前' else 1)
            if shift is not None and shift != stated:
                raise ValueError('相对日期与用户给出的天数不一致，原方案未改变。')
            shift = stated
        if shift is not None:
            baseline = (current or {}).get('spending_request', {}).get('need_on')
            if not baseline:
                raise ValueError('请先明确当前计划的用钱日期，再调整相对天数。')
            computed = (date.fromisoformat(baseline)+timedelta(days=shift)).isoformat()
            if patch.get('need_on') and patch['need_on'] != computed:
                raise ValueError('相对天数与候选日期不一致，原方案未改变。')
            patch['need_on'] = computed
        purpose = patch.pop('fund_purpose', terms.get('fund_purpose'))
        if purpose is not None and not 0 < len(purpose) <= 80:
            raise ValueError('请简短说明这笔资金的用途。')
        draft = wealth_interview.update(draft, patch, day)
        terms = {k: v for k, v in terms.items() if k not in wealth_interview.FIELDS}
        terms.update({k: v for k, v in draft.items() if k not in ('budget', 'horizon_days')})
        if draft.get('budget'):
            terms['budget_minor'] = int(Decimal(draft['budget'])*100)
        if draft.get('horizon_days'):
            terms['horizon_days'] = int(draft['horizon_days'])
        if purpose:
            terms['fund_purpose'] = purpose
        cash = pending.get('statement_reference') or ref.get('statement_reference')
        changed = False
        if request.use_statement_reference or cash:
            if not statements:
                raise ValueError('账单参考尚不可用，可以直接自报比较金额。')
            filters = cash.get('filters', {}) if cash else statements.current(context, thread) or {'period': '全部'}
            observation = statements.run('statement_query', {**filters, 'inherit': False}, context, thread)
            data = observation['data']
            if observation['status'] != 'COMPLETED' or data.get('needs_clarification'):
                return reply(ref, data.get('question') or data.get('message') or '请先明确账单参考范围。')
            changed = bool(cash and cash['dataset_version'] != data['dataset_version'])
            cash = {k: data[k] for k in ('dataset_version', 'start', 'end', 'count', 'filters',
                    'inflow_minor', 'outflow_minor', 'cash_change_minor', 'net_expense_minor', 'scope_note')}
        confirmed = pending.get('confirmed_minor') or ref.get('confirmed_minor')
        amount = terms.get('budget_minor')
        affirmative = re.fullmatch(r'(?:是|是的|确认|确认金额|确认比较金额|就按这个金额|可以)[。！! ]*', message.strip())
        explicit = re.fullmatch(r'(?:确认|就按)(?:比较金额)?\s*([0-9]+(?:\.[0-9]{1,2})?)\s*元[。！! ]*', message.strip())
        if not changed and pending.get('awaiting_amount') == amount and (affirmative or explicit and int(Decimal(explicit[1])*100) == amount):
            confirmed = amount
        draft_state = {'plan_id': key, 'terms': terms, 'mode': mode, 'confirmed_minor': confirmed, 'statement_reference': cash}
        drafts[key] = draft_state
        ref = {**ref, 'owner': owner, 'tool_draft': draft_state}
        cash_text = ''
        if cash:
            cash_text = (f"账单参考：{cash['start']} 至 {cash['end']}，{cash['count']} 条记录，版本 {cash['dataset_version']}；"
                         f"流入 {yuan(cash['inflow_minor'])} 元，流出 {yuan(cash['outflow_minor'])} 元，"
                         f"净流入 {yuan(cash['cash_change_minor'])} 元。净流入不等于可投资金额。\n")
        if not amount:
            return reply(ref, cash_text+'请确认本次准备比较多少元。日常开销、还款和备用金需要另外预留。', data={'statement_reference': cash})
        if confirmed != amount:
            draft_state['awaiting_amount'] = amount
            return reply(ref, ('账单依据已变化，请重新核对。\n' if changed else '') + cash_text +
                         f'本次比较金额是 {yuan(amount)} 元。请回复「确认金额」，或直接修改金额。尚未筛选产品。',
                         data={'proposed_amount_minor': amount, 'statement_reference': cash})
        ref.update(confirmed_minor=amount, statement_reference=cash)
        question, fields = wealth_interview.next_step(draft, day)
        if fields is None:
            return reply(ref, question)
        def ask(prompt, new_terms, field):
            ref['tool_draft']['terms'] = new_terms
            return reply(ref, prompt)
        outcome = wealth_request.screen_terms(terms, ref, owner, receipt, day, ask)
        outcome = wealth_plans.record_outcome(outcome, ref, owner, key, plans, plan, current, mode)
        if changed and outcome.get('response'):
            outcome['response'] = f"账单参考已更新到版本 {cash['dataset_version']}，已确认的比较金额 {yuan(amount)} 元保持不变。\n"+outcome['response']
        return outcome

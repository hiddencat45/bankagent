"""Conversation-local funds plans. Reuse screening; never create banking orders.

Stored only inside the existing private wealth_reference dictionary. Snapshots
contain conditions and cited comparison rows, not account balances or orders.
"""
from copy import deepcopy
import re

from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import contract_for
from bankagent.banking.wealth_reserve import yuan
from bankagent.agent.progress import call


_HYPOTHETICAL = re.compile(r'^(?:那)?(?:如果|假如|假设|要是|试算一下|试算|先看看|试试看)')
_NEW = re.compile(r'^(?:(?:新增|新建|再建)(?:一笔|一个)?|另外一笔)(?:资金)?(?:计划)?[：:，, ]*')
_ADOPT = re.compile(r'^(?:那)?(?:就按|采用|确认采用|确定采用|按)(.+?)(?:吧|执行|来比较)?$')


def next_plan_id(plans, drafts):
    return f"P{max((int(key[1:]) for key in {*plans, *drafts}), default=0)+1}"


def difference(before, after):
    """JSON-compatible changes, using the exact old/new receipt and its evidence."""
    old, new = before['rows'], after['rows']
    changes = []
    for code in dict.fromkeys([*old, *new]):
        a, b = old.get(code, {}), new.get(code, {})
        if all(a.get(field) == b.get(field) for field in ('match_status', 'recommendation_rank', 'reasons', 'recommendation_reasons')):
            continue
        changes.append({'product_code': code,
                        'before': deepcopy(a), 'after': deepcopy(b)})
    return changes


def _changes_text(changes):
    status = {'matched': '符合条件', 'excluded': '不符合条件', 'review': '待核实', None: '无记录'}
    lines = []
    material = [change for change in changes if any(change['before'].get(field) != change['after'].get(field)
                                                    for field in ('match_status', 'recommendation_rank'))]
    for change in material[:8]:
        a, b = change['before'], change['after']
        label = f"{status[a.get('match_status')]} → {status[b.get('match_status')]}"
        if a.get('recommendation_rank') != b.get('recommendation_rank'):
            label += f"；优先名次 {a.get('recommendation_rank') or '无'} → {b.get('recommendation_rank') or '无'}"
        lines.append(f"{PRODUCT_BY_CODE[change['product_code']]['short_name']}：{label}。"
                     + '；'.join(b.get('reasons') or []))
    if len(material)>8:
        lines.append(f'另有 {len(material)-8} 款资格或名次变化，完整结果见资金计划。')
    return '\n'.join(lines) or '候选资格和优先名次未变化；日期依据按新条件重新计算。'


def inactive(reference):
    if not reference.get('plans'):
        return {}
    return {k: deepcopy(reference[k]) for k in ('owner', 'plans', 'active_plan') if k in reference} | {'plan_mode': 'current'}


def _reply(reference, text, status='COMPLETED', *, view=None):
    return {'intent': 'WEALTH_EXPLANATION', 'status': status,
            'wealth_reference': reference, 'response': text,
            **({'plan_view': view} if view else {})}


def _label(key, snapshot):
    terms = snapshot.get('spending_request') or {}
    return (f"资金计划 {key}（{terms.get('fund_purpose') or '未指定用途'}）"
            f" · 比较金额 {yuan(terms['budget_minor'])} 元 · 用钱日期 {terms.get('need_on') or '未指定'}")


def _product_question(message, reference, owner):
    """Explicit catalog identity supports 'look at this', independently of a plan."""
    from bankagent.agent import wealth_dates, wealth_qa
    if re.search(r'帮我买|我要买|模拟申购|下单|帮我赎回|模拟赎回', message):
        return None
    if wealth_dates.asks_about_dates(message) or re.search(r'改成|改为|我有|我手头有|新增|新建', message):
        return None
    if wealth_qa.preference_reply(message):
        return None
    from bankagent.agent.wealth_answer import OVERVIEW, terms_outcome
    if not OVERVIEW.search(message) and not any(w in message for words in wealth_qa.TOPICS.values() for w in words):
        return None
    codes, error = wealth_qa.product_mentions(message, reference, PRODUCT_BY_CODE)
    if error:
        return _reply(reference, error, 'NEEDS_CLARIFICATION')
    # Ordinal references belong to the actual recommendation receipt.
    if wealth_qa._RANK.search(message):
        return None
    named = [PRODUCT_BY_CODE[code] for code in codes]
    if not named and OVERVIEW.search(message) and not re.search(r'产品|理财|基金|这款|这只|它', message):
        return None  # Let the main Agent resolve broad requests about a different subject.
    if (not named and not reference.get('spending_request', {}).get('asking')
            and reference.get('product_focus') in PRODUCT_BY_CODE):
        named = [PRODUCT_BY_CODE[reference['product_focus']]]
    if not named:
        return None
    if len(named) != 1:
        return _reply(reference, '请明确要核对的销售份额代码和渠道。', 'NEEDS_CLARIFICATION')
    product = named[0]
    # Recommendation reasoning must continue to use the actual comparison receipt.
    if product['code'] in reference.get('rows', {}) and wealth_qa._WHY.search(message):
        return None
    doc = contract_for(product)
    if doc and any(channel in message and channel != doc['channel'] for channel in ('微众银行', '南京银行')):
        return _reply(reference, f"当前只核验了{doc['channel']}渠道的 {product['code']}，不能套用到其他渠道。")
    if not doc:
        return _reply(reference, '此份额的渠道条款尚待核实。')
    return call('wealth_rag', lambda: terms_outcome(product, message,
                {**reference, 'owner': owner, 'product_focus': product['code']}))


def handle(message, reference, owner, read, read_day, read_clock, screen):
    from bankagent.agent import wealth_qa, wealth_request
    from bankagent.agent.scenarios.wealth import render

    reference = deepcopy(reference) if reference.get('owner') == owner else {}
    text = message.strip(' 。！？!?')
    if wealth_request.account_query(text):
        return None
    direct = _product_question(text, reference, owner)
    if direct is not None:
        return direct
    plans = reference.get('plans', {})
    drafts = reference.get('draft_plans', {})
    key = reference.get('active_plan')
    plan = plans.get(key, {})
    current, trial = plan.get('current'), plan.get('trial')
    mode = reference.get('plan_mode', 'current')
    new_plan = _NEW.match(text)
    switch = re.fullmatch(r'(?:切换到|查看|回到)(P\d+|.+?)(?:计划|方案)?', text)
    if (switch and (re.fullmatch(r'P\d+', switch[1]) or text.endswith(('计划', '方案')))
            and text not in ('查看当前方案', '查看原方案', '查看上一方案')):
        if any(key == switch[1] or draft.get('terms', {}).get('fund_purpose') == switch[1]
               for key, draft in drafts.items()):
            # Pending amounts are resumed by the typed tool's confirmation flow.
            return None
        chosen = [k for k,p in plans.items() if k == switch[1] or
                  p.get('current', {}).get('spending_request', {}).get('fund_purpose') == switch[1]]
        if len(chosen) != 1:
            return _reply(reference, '请指定资金计划编号：' + '、'.join(plans), 'NEEDS_CLARIFICATION')
        key = chosen[0]
        snapshot = plans[key].get('current')
        if not snapshot:
            return _reply(reference, '这笔计划还缺少比较条件。', 'NEEDS_CLARIFICATION')
        restored = {**deepcopy(snapshot), 'plans': plans, 'draft_plans': drafts,
                    'active_plan': key, 'plan_mode': 'current'}
        return _reply(restored, '已切回当前已确认方案。\n' + _label(key, snapshot), view='current')
    if current and text in ('当前方案', '查看当前方案', '原方案', '查看原方案', '上一方案', '查看上一方案', '取消试算', '放弃试算'):
        if '上一' in text:
            previous = plan.get('previous')
            return _reply(reference, '尚无上一已确认方案。' if not previous else
                          '上一已确认方案（历史结果，未切换当前方案）：\n' + _label(key, previous)
                          + '\n与当前方案的变化：\n' + _changes_text(difference(previous, current)),
                          view='previous' if previous else 'current')
        if '试算' in text:
            plan.pop('trial', None)
        restored = {**deepcopy(current), 'plans': plans, 'draft_plans': drafts,
                    'active_plan': key, 'plan_mode': 'current'}
        return _reply(restored, '当前已确认方案保持不变。\n' + _label(key, current), view='current')
    hypothetical = _HYPOTHETICAL.match(text)
    adoption = _ADOPT.fullmatch(text) if trial else None
    if hypothetical:
        if not current:
            return _reply(reference, '请先说明这笔资金的金额和用钱日期，再比较调整后的方案。', 'NEEDS_CLARIFICATION')
        text = text[hypothetical.end():].strip(' ，,').removesuffix('呢')
        reference = {**deepcopy(current), 'plans': plans, 'draft_plans': drafts, 'active_plan': key}
        mode = 'trial'
    elif adoption:
        value = adoption[1]
        date_terms = {}
        try:
            terms = trial['spending_request']
            date_terms = wealth_request._date_terms(value, read_day(), terms.get('month') or terms['need_on'][:7]+'-01')
        except (ValueError, TypeError):
            pass
        if value not in ('试算方案', '这个方案', '新方案') and date_terms.get('need_on') != trial['spending_request'].get('need_on'):
            return _reply(reference, '请明确采用试算中的日期，或重新试算其他日期。', 'NEEDS_CLARIFICATION')
        reference = {**deepcopy(trial), 'plans': plans, 'draft_plans': drafts, 'active_plan': key}
        # Rerun with the current authenticated business day/data, never adopt stale rows.
        text = '用钱日期改为' + trial['spending_request']['need_on']
        mode = 'adopt'
    elif new_plan:
        key = next_plan_id(plans, drafts)
        reference = {'owner': owner, 'rows': {}, 'draft_plans': drafts}
        text = text[new_plan.end():]
        if not re.search(r'理财|比较|费[用率]', text):
            text = '推荐理财：' + text
        mode, current, plan = 'current', None, {}
    elif trial and not reference.get('spending_request', {}).get('asking') and not reference.get('date_preview'):
        # A new explicit instruction applies to the current plan, not silently to a trial.
        if re.match(r'用钱日期|预算|金额|改成|改为|提前到|推迟到', text):
            reference = {**deepcopy(current), 'plans': plans, 'draft_plans': drafts, 'active_plan': key}
            mode = 'current'
    outcome = screen(text, reference, owner, read, read_day, read_clock)
    if outcome is None:
        return None
    return record_outcome(outcome, reference, owner, key, plans, plan, current, mode, text)


def record_outcome(outcome, reference, owner, key, plans, plan, current, mode, text=''):
    from bankagent.agent import wealth_qa
    from bankagent.agent.scenarios.wealth import render
    updated = outcome.get('wealth_reference')
    result = outcome.get('result') or {}
    data = result.get('data') or {}
    if result.get('operation') != 'RECOMMEND_WEALTH' or not data.get('request_answers'):
        if updated:
            outcome['wealth_reference'] = {**updated, 'plans': plans, 'active_plan': key,
                                          'plan_mode': 'trial' if mode == 'adopt' else mode}
        elif plans and text not in ('取消', '退出', '算了', '取消本次推荐', '结束本次筛选'):
            # An early refusal/unsupported change must not delete other confirmed plans.
            outcome['wealth_reference'] = {**reference, 'plans': plans, 'active_plan': key}
            if outcome.get('response'):
                outcome['response'] += '\n未生成新的比较结果，已确认方案仍保留。'
        return outcome
    snapshot = wealth_qa.receipt_context({'user_id': owner[0], 'account_id': owner[1], 'result': result})
    snapshot['spending_request'] = {**data['request_answers'], **(updated or {}).get('spending_request', {})}
    for field in ('confirmed_minor', 'statement_reference'):
        if field in reference:
            snapshot[field] = deepcopy(reference[field])
    # Preserve complete provenance in the internal snapshots; public receipts are unchanged.
    for code, row in snapshot['rows'].items():
        doc = contract_for(PRODUCT_BY_CODE[code])
        if doc:
            row.update(channel=doc['channel'], version=doc['version'])
    key = key or next_plan_id(plans, reference.get('draft_plans', {}))
    changes = difference(current, snapshot) if current else []
    if mode == 'trial':
        plan['trial'] = snapshot
        heading = '临时试算；当前已确认方案未改变。'
    else:
        if current:
            plan['previous'] = deepcopy(current)
        plan['current'] = snapshot
        plan.pop('trial', None)
        heading = '已采用新条件，上一已确认方案已保留。' if current else '已建立资金计划；未创建订单。'
        mode = 'current'
    plan['changes'] = changes
    plans[key] = plan
    drafts = deepcopy(reference.get('draft_plans', {}))
    drafts.pop(key, None)
    outcome['wealth_reference'] = {**deepcopy(snapshot), 'plans': plans, 'active_plan': key,
                                  'draft_plans': drafts, 'plan_mode': mode}
    outcome['response'] = heading + '\n' + _label(key, snapshot) + '\n' + render(result)
    if current:
        outcome['response'] += '\n与当前已确认方案比较：\n' + _changes_text(changes)
    if mode == 'trial':
        outcome['response'] += '\n回复「采用试算方案」才更新当前方案，也可以继续试算或取消试算。'
    if outcome['wealth_reference'].get('preference_id'):
        outcome['wealth_reference']['prompt'] = outcome['response']
    return outcome


def public_snapshot(snapshot):
    if not snapshot:
        return None
    return {'conditions': deepcopy(snapshot.get('spending_request', {})),
            'computed_on': snapshot.get('day'),
            'products': [{'product_code': code, **deepcopy(row)} for code, row in snapshot.get('rows', {}).items()],
            'statement_reference': deepcopy(snapshot.get('statement_reference'))}


def with_public_plan(outcome):
    if outcome is None:
        return None
    if outcome.get('operation') == 'WEALTH_TERMS':
        return outcome
    ref = outcome.get('wealth_reference') or {}
    key = ref.get('active_plan')
    plan = ref.get('plans', {}).get(key)
    if not plan or not plan.get('current') or not (outcome.get('result') or outcome.get('plan_view')):
        return outcome
    context = {'plan_id': key, 'mode': ref.get('plan_mode', 'current'),
               **({'view': outcome['plan_view']} if outcome.get('plan_view') else {}),
               **{label: public_snapshot(plan.get(label)) for label in ('current', 'trial', 'previous')},
               'changes': deepcopy(plan.get('changes', []))}
    result = deepcopy(outcome.get('result') or {'operation': 'WEALTH_PLAN', 'status': outcome['status'],
                                              'data': {}, 'error_code': None})
    result['data'].update(plan_context=context, explanation=outcome.get('response', ''))
    return {**outcome, 'result': result, 'operation': result['operation']}

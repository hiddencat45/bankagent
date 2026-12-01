"""Read-only, per-conversation spending constraints for wealth recommendations."""
import re
from datetime import date, timedelta
from decimal import Decimal

from bankagent.agent import wealth_dates, wealth_interview, wealth_purchase_time, wealth_qa, wealth_plans
from bankagent.agent.progress import tracked
from bankagent.banking.wealth import PRODUCT_BY_CODE, apply_preference, comparison, validate_profile
from bankagent.banking.wealth_no_match import group_lines, report_text
from bankagent.banking.wealth_reserve import alternatives, yuan


_CN = '零一二三四五六七八九'
_DIGITS = r'[0-9零〇一二两三四五六七八九十百千万]+'
_AMOUNT = re.compile(r'(?:我)?(?:现在|这次)?(?:有|手头有|打算投|准备投|计划投|想投|(?:预算|金额)(?:调整到|调整为|改为|改成|改到|降到|是|为)?)?'
                     r'(' + _DIGITS + r'(?:\.\d+)?万?)(?:块钱?|元|人民币)?(?:闲钱|用于理财)?')
_SPENDING = re.compile(r'要用|需要用|就用|会用|得用|[月号日]用|要花|用钱|需要这笔钱|支出|到账|[交付缴](?:款|房租|学费)')
_MONTH = r'本月|这个月|下个?月|下下个?月'
_DATE_CHANGE = r'提前到|提前至|推迟到|推迟至|延后到|延至|改到|改为|改成|调整到|调整为'
_DATE = re.compile(r'(?:(?:(\d{4})年)?(' + _DIGITS + r')月|(' + _MONTH + r'))?(' + _DIGITS + r')[日号]')
_OTHER_TASK = re.compile(r'转账|支付给|帮我付|查账|查余额|查流水|帮我买|申购|下单|帮我赎回|冻结|解冻|记账')
_ACCOUNT_QUERY = re.compile(r'(?:查(?:询)?|看(?:看|下|一下)?|核对|分析|统计|导入).{0,12}(?:账单|流水|消费|收支|余额(?!宝))|(?:我的|账户)(?:余额(?!宝)|账单)|花了多少')
_DECLINE = re.compile(r'(?:我)?(?:现在|暂时|今天|目前)?(?:先)?(?:不想|不需要|不用|不要|暂不|不做|不|别|停止|退出|结束|取消)'
                      r'(?:再|做|看|继续|向我|给我|帮我)*(?:推荐(?:理财)?|理财(?:推荐|筛选|问卷|访谈)?|投资)(?:产品)?(?:了|啦)?')
_SPLIT = re.compile(r'[，,。；;！!\n]+')
_EARLY_CASH = re.compile(r'(?:但|不过)?(?:我)?(?:中间|期间|到期前|中途|临时|提前)?(?:可能|也许|打算|需要|想)?'
                         r'(?:会|要)?(?:最多|不超过|至多)?(?:提前|临时)?(?:用到?|取用|留出|预留)(?:最多|不超过|至多)?'
                         r'(?:一部分(?:钱)?|一笔(?:钱)?|一些钱|一点钱|钱|[0-9零一二两三四五六七八九十百千万.]+(?:元|块钱?)?)')
_NO_RESERVE = ('不用预留', '不用预留了', '无需预留', '不预留', '不预留了')
_SAME_DAY = re.compile(r'(?:必须|要求|一定要)当[日天]到账')
_RELAX_SAME_DAY = re.compile(r'(?:不(?:是)?(?:必须|一定要|要求)|无需|不用)当[日天]到账')
_ANSWERS = {
    'early_redemption': {'可以': ('可提前赎回','可以提前赎回','可以提前办理赎回'), '不可以': ('不能提前赎回','不可以提前赎回')},
    'reserve': {'已预留': ('已留备用金','已经扣除并预留','已预留备用金','已预留'), '未预留': ('还没预留','未预留')},
    'debt': {'无压力': ('无借款还款压力','无压力'),
             '有还款压力': ('有还款压力',), '借款理财': ('包含借款','借款理财','这笔钱是借来的','这笔钱是借的','用借来的钱理财')},
    'loss': {'不能亏损': ('不能亏','不能亏损','不能亏本金','本金不能少','不能接受本金亏损','必须保本','要保本'),
             '接受小幅亏损': ('可以接受小幅亏损','能接受小幅亏损','接受小幅亏损'), '接受波动': ('接受波动','能接受波动'),
             '仅低风险': ('仅低风险','只考虑低风险','只接受低风险','只考虑R1')},
    'loss_acceptance': {'可以': ('仍能接受小幅亏损',), '不可以': ('不能接受亏损',)},
    'impact': {'不会': ('不会影响生活或还款','不影响生活或还款','不影响生活','不会影响'), '会': ('会影响生活或还款','会影响生活','会影响')},
    'experience': {'无经验': ('尚不了解','也没买过','没有经验','无经验','了解但没买过'), '有经验': ('有经验','买过非保本理财')},
}


def _integer(token):
    token = token.replace('两','二').replace('〇','零')
    if token.isascii() and token.isdigit():
        return int(token)
    if len(token) == 1 and token in _CN:
        return _CN.index(token)
    # Accept explicit units. Ask again for ambiguous colloquial amounts such as “两万三”.
    match = re.fullmatch(r'(?:([一二三四五六七八九])千)?零?(?:([一二三四五六七八九])百)?零?'
                         r'(?:([一二三四五六七八九]?)十)?零?([一二三四五六七八九])?', token)
    if not match or not token or re.search(r'[百千][一二三四五六七八九]$', token):
        raise ValueError
    thousands, hundreds, tens, units = match.groups()
    return (1000 * (_CN.index(thousands) if thousands else 0) + 100 * (_CN.index(hundreds) if hundreds else 0)
            + 10 * (1 if tens == '' else _CN.index(tens) if tens else 0) + (_CN.index(units) if units else 0))


def _amount(token):
    if re.fullmatch(r'\d+(?:\.\d+)?万?', token):
        value = Decimal(token.rstrip('万')) * (10000 if token.endswith('万') else 1)
    else:
        high, sep, low = token.partition('万')
        if sep and low and len(low) == 1:
            raise ValueError
        value = Decimal(_integer(high) * 10000 + (_integer(low) if low else 0) if sep else _integer(high))
    if not 0 < value <= 10**8 or value*100 != (value*100).to_integral_value():
        raise ValueError
    return int(value*100)


def _month(day, label):
    index = day.year * 12 + day.month - 1 + label.count('下')
    return date(index // 12, index % 12 + 1, 1)


def _date_terms(clause, day, anchor):
    value = re.sub(r'^(?:那就|我这笔钱|这笔钱|我)?(?:把)?(?:用钱日期|用钱时间|日期)?(?:计划|预计|最迟|需要在|'
                   + _DATE_CHANGE + r'|是|在)?', '', clause)
    value = re.sub(r'(?:之?前|那天|当天)?(?:我)?(?:可能|大概)?(?:就?要用[到上]?|需要用[到上]?|会用|得用|用钱|用|支出|要付款|要付房租|要?到账)(?:钱|这笔钱)?$', '', value)
    value = value.removesuffix('吧').replace('月的','月')
    if re.fullmatch(_MONTH + r'|(?:' + _MONTH + r')(?:底|初|中旬|左右)', value):
        label = re.match(_MONTH, value)[0]
        return {'month': _month(day,label).isoformat(), 'need_on': None}
    if value in ('明天','后天'):
        chosen = day + timedelta(days=1 if value=='明天' else 2)
    elif re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        chosen = date.fromisoformat(value)
    elif match := _DATE.fullmatch(value):
        year, month, label, number = match.groups()
        base = date.fromisoformat(anchor) if anchor else day
        if label:
            base = _month(day,label)
        if not (month or label or anchor):
            raise ValueError
        chosen = date(int(year) if year else base.year, _integer(month) if month else base.month, _integer(number))
    else:
        return {}
    if not 0 < (chosen-day).days <= 3650:
        raise ValueError
    return {'month':chosen.replace(day=1).isoformat(), 'need_on':chosen.isoformat()}


def _parse(message, day, old):
    terms = dict(old)
    unknown = []
    text = re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))', '', message)
    text = re.sub(r'(?:没有|无)借款[，,、 ]*(?:也)?(?:没有|无)还款压力', '无借款还款压力', text)
    text = re.sub(r'(?<=[元块万千])\s*(?=下个?月|本月|这个月|\d+月)', '，', text)
    text = re.sub(r'(?<=[用钱号日])\s*(?=(?:费用|费率|成本)(?:尽|低|越|优先))', '，', text)
    for clause in filter(None, (s.strip() for s in _SPLIT.split(text))):
        clause = re.sub(r'^(?:请帮我推荐理财产品|帮我推荐理财|请推荐理财|推荐理财)[：: ]*', '', clause)
        if not clause:
            continue
        expense = re.fullmatch(r'(.+?)(?:要|需要)?[交付缴](学费|房租|房款|医疗费|装修款)', clause)
        if expense:
            dated = _date_terms(expense[1], day, terms.get('month'))
            if dated:
                terms.update(dated, liquidity='固定日期', fund_purpose=expense[2])
                continue
        if re.fullmatch(r'(?:想|希望)?(?:比较)?稳(?:一点|一些|点)(?:、?到时候能取出的产品)?', clause):
            # A preference for lower risk is not permission to lose principal.
            terms['priority'] = '风险优先'
            continue
        if _RELAX_SAME_DAY.fullmatch(clause.removeprefix('我')):
            terms.pop('same_day', None)
            continue
        if _SAME_DAY.fullmatch(clause.removeprefix('我')):
            terms['same_day'] = True
            continue
        clause = re.sub(r'^预留(?:改成|改为|调整到)', '预留', clause)
        if (clause in _NO_RESERVE or _EARLY_CASH.fullmatch(clause) and re.search(r'中间|期间|中途|提前|临时|到期前|留出|预留', clause)
                or old.get('asking') == 'reserve_amount' and
                (re.fullmatch(r'(?:最多|不超过|至多)?' + _DIGITS + r'(?:\.\d+)?万?(?:元|块钱?)?',clause)
                 or clause in ('不用预留','全部预留'))):
            raw = re.search('(' + _DIGITS + r'(?:\.\d+)?万?)(?:元|块钱?)?$', clause)
            reserve = None if not raw else (0 if raw[1] in ('0','零') else _amount(raw[1]))
            if clause in _NO_RESERVE:
                reserve=0
            terms['cash_reserve'] = {'kind':('all' if clause=='全部预留' else 'unknown' if reserve is None
                                        else 'limit' if re.search('最多|不超过|至多',clause) else 'exact'), 'amount':reserve}
            continue
        if old and clause in ('其他不变','其他条件不变','其余不变','其余条件不变'):
            continue
        if terms.get('month') and re.fullmatch(r'(?:具体)?(?:日期|日子|几号)(?:还)?(?:没定|不知道|不确定)', clause):
            terms['need_on'] = None
            continue
        if old.get('asking') in ('need_on','date_error') and re.fullmatch(_DIGITS, clause):
            clause += '号'
        dated = _date_terms(clause, day, terms.get('month'))
        if dated:
            terms.update(dated)
            terms['liquidity'] = '固定日期'
            continue
        if match := _AMOUNT.fullmatch(clause):
            terms['budget_minor'] = _amount(match[1])
            continue
        if old.get('asking') and clause in ('不确定','暂时不确定','暂时不清楚','不知道'):
            if old['asking'] == 'early_redemption':
                terms['early_redemption'] = '不确定'
            continue
        if choice := wealth_qa.preference_reply(re.sub(r'^(?:改成|换成|改选)', '', clause)):
            terms['priority'] = choice
            continue
        if clause in ('可以','可以的','不能','不可以') and old.get('asking') in ('early_redemption','loss_acceptance'):
            terms[old['asking']] = '可以' if clause.startswith('可以') else '不可以'
            continue
        if clause == '但仍只考虑低风险':
            if terms.get('loss') == '接受小幅亏损':
                terms['loss_acceptance'] = '可以'
            terms['loss'] = '仅低风险'
            continue
        if clause in ('可以接受小幅亏损','能接受小幅亏损') and old.get('asking') == 'loss_acceptance':
            terms['loss_acceptance'] = '可以'
            continue
        stated = re.sub(r'^(?:但|而且|另外)?我?', '', clause)
        found = [(key,value) for key,options in _ANSWERS.items() for value,phrases in options.items() if stated in phrases]
        if found:
            terms.update(found)
        else:
            unknown.append(clause)
    return terms, unknown


def _slot_clock(day, clock):
    if clock:
        try:
            return wealth_purchase_time.planned_timestamp(day, clock, _integer)[11:]
        except (ValueError, OverflowError):
            pass
    return None


def _update_slots(pairs, prior, day, exclusive):
    """Expand each spoken group with its own clock. A named edit preserves other days."""
    result = []
    for label, clock in pairs:
        if label is None:
            missing = list(dict.fromkeys(s['day'] for s in prior if not s['time']))
            if len(missing) != 1:
                raise ValueError('请说明要修改哪一天，例如「周五改成15:30」。')
            days = missing
        else:
            days = wealth_purchase_time.redemption_days(label, day) or ['交易日']
        normalized_clock = _slot_clock(day, clock)
        for name in days:
            previous = [s for s in prior if s['day'] == name] if len(pairs) == 1 and label and not clock else []
            for slot in previous or [{'day':name, 'time':normalized_clock}]:
                if slot not in result:
                    result.append(slot)
    if len(pairs) == 1 and prior and not exclusive:
        edited_days = {s['day'] for s in result}
        if edited_days <= {s['day'] for s in prior}:
            filling = {s['day'] for s in prior if not s['time']}
            kept = [s for s in prior if s['day'] not in edited_days or (s['day'] in filling and s['time'])]
            return kept + [s for s in result if s not in kept]
    return result


def _dated_preview(reference, day, codes, purchase_at, redeem_time, target, constraints, edits):
    exceptions = dict(constraints.get('redeem_exceptions') or {})
    constraints = {**constraints, 'redeem_exceptions':exceptions}
    focus = (reference.get('date_preview') or {}).get('exception_date')
    for index, (label, action, raw_clock) in enumerate(edits):
        if label in ('那天','那一天','当天'):
            label = focus
        try:
            on = wealth_purchase_time.redemption_days(label, day)[0] if label else None
        except (ValueError, OverflowError):
            on = None
        clock = _slot_clock(day, raw_clock) if action == 'change' else None
        question = None
        if not on or date.fromisoformat(on) < day:
            question = ('date', '要单独调整哪一天的赎回安排？请写明尚未过去的年月日，例如「12月8日」。')
        elif action == 'change' and not clock:
            question = ('time', f'{on} 当天改为几点方便赎回？请说明北京时间，例如「下午四点半」。')
        if question:
            field, prompt = question
            pending = {'day':day.isoformat(), 'codes':list(codes), 'dates':[], 'target':target,
                       'purchase_at':purchase_at, 'redeem_time':redeem_time, 'constraints':constraints,
                       'exception_date':on if field == 'time' else None, 'exception_question':{'field':field, 'prompt':prompt,
                       'remaining':[(on, action, raw_clock), *edits[index+1:]]}}
            return wealth_dates.reply({**reference, 'date_preview':pending}, prompt)
        focus = on
        if action == 'restore':
            exceptions.pop(on, None)
        else:
            exceptions[on] = clock
    result = wealth_dates.redemption_preview(reference, day, codes, purchase_at, redeem_time, target, constraints,
                                             exception_date=focus if edits else None)
    if edits and edits[-1][1] == 'restore':
        result['response'] = f'本次预览中，{focus} 已恢复原赎回安排。\n' + result['response']
    return result


def _elapsed(stamp, day, read_clock):
    return bool(stamp and stamp < day.isoformat() + 'T' + read_clock().strftime('%H:%M'))


def _expired_prompt(stamp, day):
    reason = '原计划申购日已过' if stamp[:10] < day.isoformat() else '今天的计划申购时刻已过'
    return reason + '，请重新说明申购日期和北京时间，再确认用钱日期。'


def _preview_redemption(plan, reference, day, exclusive, edits, read_clock):
    if day is None:
        return wealth_dates.reply({}, '当前账户无法读取这次理财筛选。', 'REJECTED')
    pending = reference.get('date_preview') or {}
    old = reference.get('spending_request') or {}
    codes = pending.get('codes') or list(reference.get('rows') or PRODUCT_BY_CODE)
    purchase_at = pending.get('purchase_at', old.get('purchase_at'))
    target = pending.get('target') or pending.get('selected') or old.get('need_on')
    redeem_time = pending.get('redeem_time', old.get('redeem_time'))
    pairs, rest = plan
    days_label, clock = pairs[0] if pairs else (None, None)
    constraints = wealth_dates.time_constraints(reference)
    if exclusive and pairs:
        constraints['redeem_exceptions'] = {}
    prior = constraints.get('redeem_slots', [])
    if not prior and days_label and redeem_time and len(constraints.get('redeem_days', [])) > 1 and not exclusive:
        prior = [{'day':name, 'time':redeem_time} for name in constraints['redeem_days']]
    remaining = []
    purchase_stated = False
    try:
        if any(hour and re.search(r'周|星期|礼拜|[日号月]|除外|不能|没空|不方便|、', hour) for _, hour in pairs):
            raise ValueError('请写明每个可赎回日期和对应时刻，例如「周二14:30、周五16:30有空赎回」。')
        if len(pairs) > 1 or (prior and (days_label or clock)):
            slots = _update_slots(pairs, prior, day, exclusive)
            constraints.update(redeem_slots=slots, redeem_days=[])
            redeem_time = None
        elif days_label or clock:
            if clock:
                redeem_time = _slot_clock(day, clock)
            if days_label is not None:
                constraints['redeem_days'] = wealth_purchase_time.redemption_days(days_label, day)
        for part in filter(None, _SPLIT.split(rest)):
            buy = wealth_purchase_time.stated_time(part, False)
            if buy is None:
                if _OTHER_TASK.search(part):
                    return None
                remaining.append(part)
                continue
            if purchase_stated:
                raise ValueError
            purchase_stated = True
            label, hour = buy
            start = wealth_purchase_time.planned_day(label, day, purchase_at[:10] if purchase_at else None)
            purchase_at = wealth_purchase_time.planned_timestamp(start, hour, _integer)
        if _elapsed(purchase_at, day, read_clock):
            return wealth_dates.ask_for_time(reference, day, codes, '计划申购时刻已过，请重新说明申购日期和北京时间。', need_day=True)
        anchor = {'month':target[:7]+'-01'} if target else {}
        changes, unknown = _parse('，'.join(remaining), day, anchor)
        if unknown:
            raise ValueError
    except (ValueError, ArithmeticError) as error:
        invalid = {**reference, 'date_preview':{'day':day.isoformat(), 'dates':[], 'codes':codes,
                   'purchase_at':purchase_at, 'target':target, 'constraints':wealth_dates.time_constraints(reference),
                   'redeem_time':pending.get('redeem_time', old.get('redeem_time')), 'needs_restatement':True}}
        prompt = str(error) if str(error).startswith('请') else '请重新说明完整的用钱日期、申购时间、可赎回时段和其他必须满足的条件。'
        return wealth_dates.reply(invalid, prompt)
    return _dated_preview(reference, day, codes, purchase_at, redeem_time, changes.get('need_on', target),
                          {**constraints, **changes}, edits)


def after_decline(message):
    text = re.sub(r'(?<=[财荐了])(?=(?:我)?只(?:想|要)(?:查|看))', '，', message)
    clauses = [part.strip() for part in _SPLIT.split(text.strip(' 。！？!?')) if part.strip()]
    if any(_DECLINE.fullmatch(part) for part in clauses):
        return '，'.join(part for part in clauses if not _DECLINE.fullmatch(part))
    return None


def account_query(message):
    return bool(_ACCOUNT_QUERY.search(message) or re.fullmatch(
        r'(?:本月|上月|这个月|这周|本周|今天)?(?:的)?(?:余额|账户余额|账单|流水|消费明细|消费去向|支出)[。？?]?', message.strip()))


def handle(message, reference, owner, read, read_day, read_clock):
    return wealth_plans.with_public_plan(wealth_plans.handle(
        message, reference, owner, read, read_day, read_clock, _handle))


def _handle(message, reference, owner, read, read_day, read_clock):
    reference = reference if reference.get('owner') == owner else {}
    old = reference.get('spending_request', {})
    if not old and reference.get('rows') and not reference.get('fixed'):
        old = {'liquidity':'可等待'}
    report = reference.get('no_match')
    message = message.strip().rstrip('。！!')
    if reference and message in ('取消','退出','算了','取消本次推荐','结束本次筛选'):
        return {'wealth_reference': {}, 'status':'COMPLETED', 'intent':'WEALTH_REQUEST', 'response':'已结束这次理财筛选。'}
    if account_query(message):
        return None
    proposed = reference.get('date_preview')
    pending = proposed or {}
    confirming_date = False
    in_screening = bool(old and reference.get('fixed') and (reference.get('rows') or reference.get('catalog_timing')))
    if (reference.get('rows') and '赎回' in message and '周末' in message
            and re.search(r'能用吗|能用么|能不能用|能到账吗|能否到账|可以用吗', message)
            and not re.search(r'我只能|我只有|有空|改成', message)):
        return None
    plan_text = message
    if wealth_purchase_time.mentions_clock(message):
        for code, product in PRODUCT_BY_CODE.items():
            plan_text = plan_text.replace(product['name'],'').replace(product['short_name'],'').replace(code,'')
    discussing_time = in_screening and (proposed or (old.get('purchase_at') and not old.get('asking')))
    plan = wealth_purchase_time.stated_time(plan_text, bool(discussing_time))
    dated_followup = old.get('redeem_days') and re.search(r'周|星期|礼拜|工作日|交易日|只有.+[日号]', message)
    discussing_slots = old.get('redeem_slots') and not old.get('asking')
    redemption_context = ('redeem_time' in pending or dated_followup or discussing_slots) and not pending.get('awaiting_time')
    edits, remainder = wealth_purchase_time.dated_edits(message)
    redeem_slot = wealth_purchase_time.redemption_plan(remainder if edits else message,
        redemption_context or (edits and '赎回' in message))
    question = pending.get('exception_question')
    if question and edits:
        edits.extend(question['remaining'][1:])
    elif question:
        if _OTHER_TASK.search(message) or re.search(r'订单|撤单', message):
            return None
        edits = wealth_purchase_time.complete_dated_edit(question, message)
        if not edits:
            return wealth_dates.preview_reply(message, reference, _date_terms)
        remainder, redeem_slot = '', None
    if edits and not (redeem_slot or in_screening or question):
        edits = []
        redeem_slot = wealth_purchase_time.redemption_plan(message, redemption_context)
    if edits and not redeem_slot:
        redeem_slot = ([], remainder)
    if re.search(r'帮我(?:买|赎回|申购)|模拟(?:申购|赎回)|下单|撤单|订单', message):
        redeem_slot = None
    # A bare clock while clarifying redemption belongs to that slot.
    if redeem_slot:
        plan = None
    if (plan or redeem_slot) and old.get('asking') == 'restate':
        return wealth_dates.reply(reference, '上次还有一项条件尚未确认。请先完整重述预算、用钱日期和必须满足的条件。')
    if (plan or redeem_slot) and not in_screening:
        old = {**old, 'liquidity':'固定日期'}
        reference = {'owner':owner, 'fixed':True, 'rows':{}, 'spending_request':old, 'catalog_timing':True}
        report = proposed = None
    redeem_time = pending.get('redeem_time', old.get('redeem_time'))
    purchase_at = pending.get('purchase_at', old.get('purchase_at'))
    target = pending.get('target') or pending.get('selected') or old.get('need_on')
    constraints = wealth_dates.time_constraints(reference)
    has_times = redeem_time or constraints.get('redeem_slots')
    if redeem_slot:
        return _preview_redemption(redeem_slot, reference, read_day(),
                                  bool(re.search(r'只有|只能|只保留', remainder if edits else message)), edits, read_clock)
    if plan or (in_screening and not _OTHER_TASK.search(message.replace('申购截止','截止'))):
        if plan or wealth_dates.asks_about_dates(message):
            day = read_day()
            if day is None:
                return wealth_dates.reply({}, '当前账户无法读取这次理财筛选。', 'REJECTED')
            codes = list(PRODUCT_BY_CODE) if reference.get('catalog_timing') else [code for code in reference['rows'] if code in PRODUCT_BY_CODE]
            named, error = wealth_qa.product_mentions(message, reference, codes)
            if error:
                return wealth_dates.reply(reference, error)
            if not named and re.search(r'这款|这只|该产品|它的', message):
                focus = reference.get('focus')
                ranked = [c for c,row in reference.get('rows', {}).items() if row.get('recommendation_rank')]
                if focus in codes:
                    named = [focus]
                elif len(ranked) == 1:
                    named = ranked
                else:
                    return wealth_dates.reply(reference, '请说明是哪款产品，例如「第一款最早几号能用钱」。')
            if len(named) == 1:
                reference = {**reference, 'focus':named[0]}
            scope = named or (proposed['codes'] if proposed and plan else codes)
            previous = (proposed or {}).get('purchase_at') or old.get('purchase_at')
            if not plan and wealth_purchase_time.mentions_clock(message):
                return wealth_dates.ask_for_time(reference, day, scope,
                    '请单独说明哪一天、几点申购，例如「今天16:30能买」，以便核对该渠道的截止时间。')
            if plan:
                label, clock = plan
                prior_day = (proposed or {}).get('on') or (previous[:10] if previous else None)
                on = None
                try:
                    if (proposed or {}).get('need_day') and not label:
                        raise ValueError
                    on = wealth_purchase_time.planned_day(label, day, prior_day)
                    if on < day:
                        raise ValueError
                    hint = (proposed or {}).get('clock') or ''
                    if re.fullmatch(r'上午|下午|凌晨|早上|晚上|中午', clock) and re.match(_DIGITS,hint):
                        clock += hint
                    previous = wealth_purchase_time.planned_timestamp(on, clock, _integer)
                except (ValueError, OverflowError):
                    return wealth_dates.ask_for_time(reference, day, scope,
                        '请明确计划申购的日期和北京时间，可以说「今天下午四点半能买」或「今天16:30能买」。',
                        on if on and on >= day else None, clock, need_day=on is None or on < day)
            elif proposed and proposed.get('awaiting_time'):
                return wealth_dates.reply(reference, '请先补充计划申购的日期和北京时间。')
            if _elapsed(previous, day, read_clock):
                return wealth_dates.ask_for_time(reference, day, scope, _expired_prompt(previous, day), need_day=True)
            if 'redeem_time' in pending and (not has_times or any(not s['time'] for s in constraints.get('redeem_slots', []))):
                return wealth_dates.redemption_preview(reference, day, scope, previous, None, target, constraints)
            if plan and has_times and target:
                return wealth_dates.redemption_preview(reference, day, scope, previous, redeem_time, target, constraints)
            return wealth_dates.preview(reference, day, scope, previous, redeem_time)
        if proposed:
            decision = wealth_dates.preview_reply(message, reference, _date_terms)
            if 'redeem_time' in proposed:
                selection = decision if isinstance(decision, str) else None
                if isinstance(decision, dict):
                    updated = decision.get('wealth_reference', {}).get('date_preview', {})
                    selection = updated.get('selected')
                if selection and (not has_times or selection != proposed.get('target')):
                    return wealth_dates.redemption_preview(reference, read_day(), proposed['codes'], purchase_at,
                                                          redeem_time, selection, constraints)
            if isinstance(decision, dict):
                return decision
            if decision:
                confirming_date = True
                message = '用钱日期改为'+decision
                baseline = reference.get('before_adjustment') or old
                old = {k:v for k,v in baseline.items() if k!='asking'}
                old.update(constraints)
                if redeem_time:
                    old['redeem_time'] = redeem_time
                elif constraints.get('redeem_slots'):
                    old.pop('redeem_time', None)
                if proposed.get('purchase_at'):
                    old['purchase_at'] = proposed['purchase_at']
    active = bool(old.get('asking'))
    explicit_choice = wealth_qa.requested_preference(message) if old else None
    starts = (_SPENDING.search(message) and re.search(r'下个?月|本月|这个月|月底|[月日号]|\d{4}-\d{2}-\d{2}', message)
              and (old or re.search(r'理财|投资|比较|稳一点|费率|费用(?:尽量低|优先|越低越好)', message))
              and not re.search(r'为什么|为何|推荐理由', message))
    reserve_input = any(_EARLY_CASH.fullmatch(s.strip()) or s.strip() in _NO_RESERVE
                        or re.match(r'预留(?:改成|改为|调整到)', s.strip()) for s in _SPLIT.split(message))
    starts = starts or (message.startswith('本次理财预算') and _AMOUNT.fullmatch(message.removeprefix('本次理财')))
    if message.startswith('本次理财预算') and starts:
        message = message.removeprefix('本次理财')
    if not old and not starts and not _OTHER_TASK.search(message):
        plain_cash = re.fullmatch(r'(?:我)?(?:有|手头有|预算)'+_DIGITS+r'(?:块钱?|元)?[，, ]*'
                                  r'(?:我)?(?:下个?月|本月|这个月|月底|明天|后天|[0-9]+月[0-9]+[日号])(?:就)?(?:要用|需要用|用钱)(?:这笔钱|钱)?', message)
        if plain_cash or _EARLY_CASH.fullmatch(message):
            return {'status':'NEEDS_CLARIFICATION', 'response':'你想用这笔金额做什么？可以查看账户余额，或核对账单里的收支。'}
    if _OTHER_TASK.search(message) or not (starts or old):
        return None
    def ask(prompt, terms, field):
        updated = {**reference, 'owner':owner, 'rows':reference.get('rows', {}) if report else {},
                   'spending_request':{**terms,'asking':field}}
        if report:
            updated.setdefault('before_adjustment', old)
        return {'status':'NEEDS_CLARIFICATION','intent':'WEALTH_REQUEST', 'response':prompt,
                'wealth_reference':updated}
    if old.get('asking') == 'early_redemption' and message == '想先了解赎回规则':
        return ask('普通赎回须先满足最低持有期，在开放日按渠道截止时间提交，之后还要等待确认和到账。\n'
                   '为了赶在用钱日期前到账，是否可以提前办理赎回、预留等待时间？若不可以或不确定，暂不能确认匹配。', old, 'early_redemption')
    if old.get('asking') == 'reserve_amount' and message in ('不确定','还没确定','暂时不清楚','不知道'):
        return ask('预留额会影响这次可选的产品。可以先给一个上限，例如「最多5000元」，'
                   '我会比较这个范围里的结果。也可以稍后补充或取消本次筛选。', old, 'reserve_amount')
    if report:
        confirmed = reference.get('before_adjustment', old)
        if re.fullmatch(r'(?:我)?(?:保持现有条件|保持原条件|暂不调整|不调整|日期不能改|日期不变|预算不变)', message):
            kept = {k:v for k,v in reference.items() if k != 'before_adjustment'}
            return {'status':'COMPLETED', 'intent':'WEALTH_EXPLANATION',
                    'wealth_reference':{**kept, 'spending_request':confirmed},
                    'response':'已保留本次条件。按上次筛选结果，0 款符合条件。'}
        # Keep an explicit unchanged condition when the user changes a different field.
        parts = [part.strip() for part in _SPLIT.split(message)]
        if len(parts) == 2:
            for kept, edit in (parts, reversed(parts)):
                if ((re.fullmatch(r'(?:用钱)?日期(?:不变|不能改|不用改)', kept) and re.search(r'预算|金额', edit))
                        or (re.fullmatch(r'预算(?:不变|不能改|不用改)', kept) and re.search(r'日期|用钱|推迟|提前', edit))):
                    message = edit
                    break
        willingness = r'(?:我)?(?:只)?(?:愿意|可以|能|想)?(?:调整|改一下|改)'
        if re.fullmatch(willingness + r'(?:用钱)?(?:日期|时间)', message) or message in ('日期可以调整','日期可以改','可以晚几天','我可以多等几天'):
            return ask('具体改到哪一天用钱？请告诉我月、日。也可以先问「最早几号能用上这笔钱」。', confirmed, 'need_on')
        if re.fullmatch(willingness + r'(?:预算|金额)', message) or message in ('预算可以调整','预算可以改'):
            return ask('这次的预算改为多少元？', confirmed, 'budget')
        if active and message in ('不确定','暂时不确定','暂时不清楚','不知道','还没定'):
            return ask('等你确定新值后再筛选，也可以回复「保持现有条件」。', old, old['asking'])
        if (re.search(r'(?:哪些|哪几款|哪款).*(?:来不及|赶不上|太晚|待核实|不确定|不清楚|没选上)', message)
                or re.fullmatch(r'为什么(?:没有|都没有)(?:合适的?)?(?:产品|推荐)?', message.rstrip('？?'))):
            late = bool(re.search(r'来不及|赶不上|太晚', message))
            uncertain = bool(re.search(r'待核实|不确定|不清楚', message))
            key = ('late' if late else 'unverified') if late != uncertain else None
            answer = '\n'.join(group_lines(report, key)) if key else report_text(report)
            return {'status':'COMPLETED', 'intent':'WEALTH_EXPLANATION', 'wealth_reference':reference,
                    'response':answer}
        message = re.sub(r'^(?:那就|我愿意|我想|只)(?=把|调整|改|预算|日期)', '', message).removeprefix('把')
        message = re.sub(r'^(?:调整|改)(预算|金额|用钱日期|日期)(?=为|到|成)', r'\1改', message)
    if old and re.fullmatch(r'(?:我的?)?(?:用钱日期|用钱时间|日期)(?:要|需要)?(?:提前|推迟|延后)(?:了|一点|几天)?', message):
        return ask('具体改到哪一天用钱？请告诉我月、日。', old, 'need_on')
    constraint_change = re.match(_DATE_CHANGE + r'|改选|换成|预算|金额|(?:把)?(?:用钱)?日期|用钱时间|(?:我)?(?:不能亏|本金不能少|必须|只考虑)', message)
    stated = message.removeprefix('我')
    constraint_change = (constraint_change or any(stated in phrases for options in _ANSWERS.values() for phrases in options.values())
                         or re.match(r'(?:明天|后天)(?:就)?(?:要用|用钱|需要)', stated)
                         or _RELAX_SAME_DAY.fullmatch(stated) or _SAME_DAY.fullmatch(stated)
                         or old and wealth_qa.preference_reply(message))
    direct_value = report and (_DATE.fullmatch(message) or message in ('明天','后天') or re.fullmatch(r'\d{4}-\d{2}-\d{2}', message)
                               or wealth_qa.preference_reply(message))
    if not active and not starts and not constraint_change and not reserve_input:
        if not (direct_value or explicit_choice or (reference.get('preference_id') and wealth_qa.preference_reply(message))):
            return None
    result = read()
    if result['status'] != 'COMPLETED':
        return {'scenario':'wealth','result':result,'status':result['status']}
    data = result['data']
    day = date.fromisoformat(data['day'])
    if _elapsed(old.get('purchase_at'), day, read_clock):
        codes = proposed['codes'] if proposed else list(reference['rows'])
        return wealth_dates.ask_for_time(reference, day, codes or list(PRODUCT_BY_CODE), _expired_prompt(old['purchase_at'], day), need_day=True)
    if confirming_date and day.isoformat() != proposed['day']:
        if has_times:
            refreshed = wealth_dates.redemption_preview(reference, day, proposed['codes'], purchase_at,
                                                        redeem_time, decision, constraints)
        else:
            refreshed = wealth_dates.preview(reference, day, proposed['codes'], proposed.get('purchase_at'))
        refreshed['response'] = '模拟日期已变化，请核对新的到账推算后再确认。\n'+refreshed['response']
        return refreshed
    if confirming_date:
        reference = {k:v for k,v in reference.items() if k not in ('date_preview','catalog_timing','before_adjustment')}
    if old.get('asking') == 'restate':
        if not starts:
            return ask('还有一项条件尚未确认。请一起重述预算、用钱日期和必须满足的条件，我再重新筛选。', {}, 'restate')
        old = {}
    slot = old.get('asking') if report else None
    expected = {'budget':'budget_minor', 'need_on':'need_on', 'date_error':'need_on'}.get(slot)
    parse_from = {k:v for k,v in old.items() if k != expected}
    try:
        terms, unknown = _parse(explicit_choice or message, day, parse_from)
    except (ValueError, ArithmeticError):
        return ask('请核对金额和实际用钱日期。金额可以写成阿拉伯数字加「元」，日期请写明年月日。', old,
                   'date_error' if old.get('asking') in ('need_on','date_error') else slot or 'clarify')
    if terms.get('same_day') and not unknown:
        kept = {'owner':owner, 'rows':{}, 'spending_request':{k:v for k,v in terms.items() if k != 'asking'}}
        return {'status':'COMPLETED','intent':'WEALTH_REQUEST','wealth_reference':kept,
                'response':'你要求当天到账。目前这些份额的资料无法核实当日到账，本次没有符合该条件的推荐。'}
    if expected:
        allowed = {expected} if expected == 'budget_minor' else {expected, 'month', 'liquidity'}
        if expected not in terms or any(k not in allowed and old.get(k)!=v for k,v in terms.items()):
            prompt = '请给出新的预算金额。' if expected == 'budget_minor' else '请给出新的用钱日期。'
            return ask(prompt + '也可以回复「保持现有条件」。', old, slot)
    if unknown:
        if report:
            return ask('还不能确认「'+'、'.join(unknown)+'」。请重新说明这次想改的条件和新值。', old, old.get('asking','clarify'))
        if starts or constraint_change or any(re.search(r'必须|不能|不得|不超|不高于|最多|上限|只[要能选接考]|保本|至少|R[1-5]|%', s) for s in unknown):
            return ask('还不能核实条件「'+'、'.join(unknown)+'」。请完整重述预算、用钱日期和需要比较的条件。', {}, 'restate')
        if not starts and not active and not constraint_change:
            return None
        return ask('还需要确认「'+'、'.join(unknown)+'」的含义。请按实际情况补充说明。', terms, old.get('asking','clarify'))
    if proposed and not confirming_date and terms.get('need_on') != (reference.get('before_adjustment') or old).get('need_on'):
        return wealth_dates.reply(reference, '请单独选定并确认新的用钱日期。其他条件如需调整，可以另行说明。')
    return screen_terms(terms, reference, owner, result, day, ask)


@tracked('wealth_screening')
def screen_terms(terms, reference, owner, result, day, ask):
    """Shared deterministic comparison after text/model candidate validation."""
    data = result['data']
    fixed = terms.get('liquidity','固定日期') == '固定日期'
    if fixed and not terms.get('need_on'):
        month = date.fromisoformat(terms['month']).strftime('%Y年%m月') if terms.get('month') else ''
        summary = []
        if 'budget_minor' in terms:
            amount = format(Decimal(terms['budget_minor'])/100, ',.2f').removesuffix('.00')
            summary.append(f'预算 {amount} 元')
        if terms.get('priority'):
            summary.append(terms['priority'])
        prefix = '，'.join(summary)+'。' if summary else ''
        return ask(f'{prefix}{month}具体哪一天要用这笔钱？', terms, 'need_on')
    profile = data['profile']['answers'] if data.get('profile_valid') else {}
    answers = {**profile, **{k:v for k,v in terms.items() if k not in (
        'asking','month','purchase_at','redeem_time','redeem_days','redeem_slots','redeem_exceptions','cash_reserve','fund_purpose')}}
    if fixed:
        answers.update(liquidity='固定日期', horizon_days=(date.fromisoformat(terms['need_on'])-day).days)
    if fixed and answers['horizon_days'] <= 0:
        return ask('之前的用钱日期已到，请重新说明具体日期。', terms, 'need_on')
    if not answers.get('budget_minor'):
        return ask('这次计划拿多少钱理财？可以直接说“一万元”。', terms, 'budget')
    if fixed and answers.get('early_redemption') in ('不可以','不确定') and not profile:
        return {'status':'COMPLETED','intent':'WEALTH_REQUEST','wealth_reference':{},
                'response':'按这次用钱日期筛选需要提前办理普通赎回。尚不能确认能为你预留到账时间，因此本次没有推荐。'}
    if fixed and not answers.get('early_redemption'):
        return ask('为了赶在用钱日期前到账，是否可以提前办理赎回、预留等待时间？若不可以或不确定，暂不能确认匹配。', terms, 'early_redemption')
    if answers.get('loss') == '仅低风险' and not answers.get('loss_acceptance'):
        return ask('低风险也不保本。你能接受本金发生小幅亏损吗？还是本金不能少？', terms, 'loss_acceptance')
    if not profile:
        draft = {k:v for k,v in answers.items() if k in wealth_interview.FIELDS}
        draft['budget'] = str(Decimal(answers['budget_minor'])/100)
        question, fields = wealth_interview.next_step(draft, day)
        if not fields:
            if draft.get('loss') == '不能亏损' or draft.get('loss_acceptance') == '不可以' or draft.get('debt') in ('借款理财','有还款压力') or draft.get('impact') == '会':
                return {'status':'COMPLETED','intent':'WEALTH_REQUEST','wealth_reference':{},'response':question}
            return ask(question, terms, 'loss_acceptance' if '低风险也不保本' in question else 'needs')
        terms.setdefault('free_cash_minor', answers['budget_minor'])
        answers.update(purpose=fields['purpose'], income=fields['income'], free_cash_minor=terms['free_cash_minor'])
    answers.setdefault('priority','综合比较')
    timing = {key:terms.get(key) for key in ('purchase_at','redeem_time','redeem_days','redeem_slots','redeem_exceptions')}
    note = ''
    if reserve := terms.get('cash_reserve'):
        gross = answers['budget_minor']
        value = gross if reserve['kind'] in ('unknown','all') else reserve['amount']
        if value > gross:
            return ask(f'预留额超过本次总额 {yuan(gross)} 元，请重新填写预留金额。', terms, 'reserve_amount')
        if reserve['kind'] in ('unknown','limit'):
            plans = alternatives(answers, day, value, timing)
            if len(plans)>1:
                examples = list(plans.items())
                details = '；'.join(f'留 {yuan(amount)} 元时有 {len(key[0])} 款符合条件'
                                   for key, amount in (examples[0], examples[-1]))
                return ask(f'按总额 {yuan(gross)} 元试算，{details}。你准备预留多少元提前使用？',terms,'reserve_amount')
            if reserve['kind']=='unknown':
                value=0
            note=f'在预留 0 至 {yuan(gross if reserve["kind"]=="unknown" else value)} 元的范围内，候选和排序一致。'
        if value==gross:
            return {'status':'COMPLETED','intent':'WEALTH_REQUEST','wealth_reference':{
                'owner':owner,'rows':{},'spending_request':{k:v for k,v in terms.items() if k!='asking'}},
                'response':f'总额 {yuan(gross)} 元全部留作提前用款，可用于理财的金额为 0 元。'}
        answers['budget_minor']=gross-value
        note+=f'总额 {yuan(gross)} 元，按预留 {yuan(value)} 元计算，可比较的预算为 {yuan(gross-value)} 元。'
    if not validate_profile(answers):
        return ask('请核对本次金额、用钱日期和风险条件。', terms, 'clarify')
    screened = comparison(answers, day, **timing)
    scoped = {**data, **screened, 'request_answers':answers, 'needs_deadline':answers.get('need_on')}
    if note:
        scoped['reserve_note']=note
    if terms.get('purchase_at'):
        scoped['purchase_at'] = terms['purchase_at']
    if terms.get('redeem_time'):
        scoped['redeem_time'] = terms['redeem_time']
    if terms.get('redeem_days'):
        scoped['redeem_days'] = terms['redeem_days']
    if terms.get('redeem_slots'):
        scoped['redeem_slots'] = terms['redeem_slots']
    if terms.get('redeem_exceptions'):
        scoped['redeem_exceptions'] = terms['redeem_exceptions']
    for key in ('no_match', 'preference_question', 'ranking_priority'):
        if key not in screened:
            scoped.pop(key, None)
    terms.pop('asking',None)
    result = {**result, 'data':scoped}
    if 'preference_question' in screened and terms.get('priority') == '综合比较':
        result = apply_preference(result, '综合比较')
    return {'scenario':'wealth','intent':'WEALTH_REQUEST','operation':'RECOMMEND_WEALTH','status':'COMPLETED',
            'result':result, 'wealth_reference':{'owner':owner,'rows':{},'spending_request':terms}}

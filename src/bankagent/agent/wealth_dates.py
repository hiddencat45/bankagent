"""Preview ordinary-redemption dates against the last screening receipt."""
import re
from datetime import date, datetime, time

from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import (assess_deadline, contract_for, ordinary_cash_window,
                                               redemption_days_label, redemption_slots_label, redemption_exceptions_label)


def asks_about_dates(text):
    return (('最早' in text or '最迟' in text) and
            re.search(r'几号|几日|哪天|哪一天|什么时候|日期|何时|几天', text) and
            re.search(r'到账|用钱|用上|能用|可用|拿到|取用|支出', text))


def reply(reference, text, status='NEEDS_CLARIFICATION'):
    return {'intent':'WEALTH_EXPLANATION', 'status':status, 'response':text, 'wealth_reference':reference}


def ask_for_time(reference, day, codes, prompt, on=None, clock=None, need_day=False):
    previous = reference.get('date_preview') or {}
    pending = {**{k:previous[k] for k in ('redeem_time','target','constraints') if k in previous},
               'day':day.isoformat(), 'codes':list(codes), 'dates':[], 'awaiting_time':True,
               'on':on.isoformat() if on else None, 'clock':clock, 'need_day':need_day}
    return reply({**reference, 'date_preview':pending}, prompt)


def time_constraints(reference):
    saved = reference.get('spending_request') or {}
    return {'redeem_days':saved.get('redeem_days', []), 'redeem_slots':saved.get('redeem_slots', []),
            'redeem_exceptions':saved.get('redeem_exceptions', {}),
            **(reference.get('date_preview') or {}).get('constraints', {})}


def _missing_clock(slots):
    missing = next((s['day'] for s in slots if not s['time']), None)
    return f'{missing}几点方便提交普通赎回？请写明北京时间，例如「{missing}下午两点半」。' if missing else None


def _editing_schedule(reference, preview):
    return (preview.get('exception_date') and preview.get('selected')
            and preview['selected'] == reference.get('spending_request', {}).get('need_on'))


def redemption_preview(reference, day, codes, purchase_at, redeem_time, target, constraints, exception_date=None):
    if day is None:
        return reply({}, '当前账户无法读取这次理财筛选。', 'REJECTED')
    pending = {'day':day.isoformat(), 'codes':list(codes), 'dates':[], 'purchase_at':purchase_at,
               'redeem_time':redeem_time, 'target':target, 'constraints':constraints}
    updated = {**reference, 'date_preview':pending}
    if exception_date:
        pending['exception_date'] = exception_date
    days = constraints.get('redeem_days')
    label = redemption_days_label(days) if days else '工作日'
    slots = constraints.get('redeem_slots') or []
    if prompt := _missing_clock(slots):
        return reply(updated, prompt)
    if not redeem_time and not slots:
        return reply(updated, f'{label}几点方便提交普通赎回？请写明北京时间，例如「下午四点半」。')
    schedule = redemption_slots_label(slots) if slots else f'{label} {redeem_time}'
    exceptions = constraints.get('redeem_exceptions', {})
    if exceptions:
        schedule += '，单日安排为' + redemption_exceptions_label(exceptions)
    if not target or date.fromisoformat(target) <= day:
        return reply(updated, f'已记下{schedule} 可赎回。具体哪一天要用这笔钱？请告诉我月、日。')
    if purchase_at and date.fromisoformat(purchase_at[:10]) < day:
        return ask_for_time(updated, day, codes, '原计划申购日已过，请说明新的申购日期和北京时间。', need_day=True)
    stamp = datetime.fromisoformat(purchase_at) if purchase_at else None
    start = stamp.date() if stamp else day
    buy = purchase_at.replace('T',' ') if stamp else f'{day}，申购时刻未定，须覆盖截止前后两种情形'
    deadline = date.fromisoformat(target)
    clock = time.fromisoformat(redeem_time) if redeem_time else None
    calendar = '休市日能否提交按各份额条款核对，确认和到账按交易日推算。' if days or slots or exceptions else '只计沪深市场开放的交易日。'
    lines = [f'用钱日 {target}，按前一自然日结束前到账倒推。计划申购 {buy}。'
             f'按{schedule}（北京时间）提交普通赎回。{calendar}']
    labels = {'matched':'按条款可按时到账','review':'按时到账待核实','excluded':'确定来不及到账'}
    groups = {status:[] for status in labels}
    for code in codes:
        p = PRODUCT_BY_CODE[code]
        contract = contract_for(p)
        row = reference['rows'].get(code, {})
        name = f"{p['short_name']}（{code}）"
        if not contract or (not reference.get('catalog_timing') and
                (row.get('document_hash') != contract['sha256'] or row.get('source') != contract['source'])):
            groups['review'].append(f'{name} · 条款版本待核实。')
            continue
        status, reason = assess_deadline(p, start, deadline, stamp.time() if stamp else None, clock, days, slots, exceptions)
        detail = f'{name} · {reason}'
        if row.get('other_conditions'):
            detail += '上次筛选的其他限制：' + '、'.join(row['other_conditions']) + '。'
        groups[status].append(detail)
    lines.append('；'.join(f'{label} {len(groups[status])} 款' for status, label in labels.items()) + '。')
    for status, entries in groups.items():
        if entries:
            lines.extend(['', labels[status], *entries])
    pending['selected'] = target
    decline = '结束本次推算' if reference.get('catalog_timing') else '保持原日期'
    if _editing_schedule(reference, pending):
        lines.append('回复「确认赎回安排」后按新时段重新筛选，也可以选择「保留原安排」。')
    else:
        lines.append(f'确认这组时间后重新筛选，可回复「确认改到{target}」；要保留原条件，请回复「{decline}」。')
    return reply(updated, '\n'.join(lines))


def preview(reference, day, codes, purchase_at=None, redeem_time=None):
    known, unknown, blocked = [], {}, {}
    stamp = datetime.fromisoformat(purchase_at) if purchase_at else None
    start = stamp.date() if stamp else day
    clock = time.fromisoformat(redeem_time) if redeem_time else None
    constraints = time_constraints(reference)
    days = constraints['redeem_days']
    slots = constraints['redeem_slots']
    exceptions = constraints['redeem_exceptions']
    for code in codes:
        product = PRODUCT_BY_CODE[code]
        name = product['short_name']
        row = reference['rows'].get(code, {})
        contract = contract_for(product)
        catalog_only = reference.get('catalog_timing', False)
        if not contract or (not catalog_only and
                (row.get('document_hash') != contract['sha256'] or row.get('source') != contract['source'])):
            unknown.setdefault('该份额的条款版本需要重新核实', []).append(name)
            continue
        window = ordinary_cash_window(product, start, stamp.time() if stamp else None, clock, days, slots, exceptions)
        timing = (f"{window.cutoff_note}（{contract['channel']}，{contract['version']}，"
                  f"{contract['passages']['application']['locator']}）。" if window.cutoff_note else '')
        conditions = row.get('other_conditions')
        if not catalog_only and (conditions is None or conditions):
            reason = '、'.join(conditions or ['请先重新核对本次筛选条件'])
            blocked.setdefault(timing + reason, []).append(name)
            continue
        if window.unknown:
            unknown.setdefault(timing + window.unknown, []).append(name)
            continue
        early, late = window.before_cutoff, window.after_cutoff
        pages = '、'.join(dict.fromkeys(contract['passages'][k]['locator'] for k in ('holding','application','cash')))
        by = (f'{window.cutoff_note}，最迟 {late.cash_by} 到账' if stamp else
              f'赶上申购截止，最迟 {early.cash_by} 到账。错过截止，最迟 {late.cash_by} 到账'
              if early.cash_by != late.cash_by else f'两种申购时点的到账上限都是 {late.cash_by}')
        basis = '按该申购时点推算' if stamp else '按较晚一档推算'
        effective = f" {late.clock:%H:%M} 提交，{late.effective_redemption} 计为有效申请日" if late.clock else " 申请普通赎回"
        detail = (f"{name}（{code}）可从 {window.spend_on} 安排支出。{by}。\n"
                  f"  {basis}，{late.application} 受理，{late.subscribed} 确认申购，最低持有"
                  f"{product['hold_days']}天，{late.redemption}{effective}，{late.confirmed} 确认，"
                  f"确认后{contract['cash_days_after_confirmation']}个工作日内到账。"
                  f"\n  {contract['passages']['application']['text']}依据为{contract['channel']}代销条款（{contract['version']}，{pages}）。")
        known.append((window.spend_on.isoformat(), name, detail))
    known.sort()
    dates = sorted({d for d, _, _ in known})
    committed = reference.get('before_adjustment') or reference['spending_request']
    current = committed.get('need_on')
    lines = [f'本次用钱日期仍是 {current}。' if current else '本次用钱日期尚未确定。']
    if reference.get('catalog_timing'):
        lines.append('先比较各份额的条款。确认用钱日后，再结合你的预算和风险条件筛选。')
    if dates:
        names = '、'.join(name for d, name, _ in known if d == dates[0])
        scope = '仅按产品条款推算' if reference.get('catalog_timing') else '在符合其余条件、且能核实到账上限的产品中'
        lines.append(f'{scope}，最早可安排 {dates[0]} 用钱（{names}）。')
    start_label = stamp.strftime('%Y-%m-%d %H:%M（北京时间）') if stamp else str(start)
    redemption_slot = f' {redeem_time}（北京时间）' if redeem_time else '截止前'
    available = f'首个符合{redemption_days_label(days)}安排的可提交日' if days else '首个可赎回交易日'
    if slots:
        available, redemption_slot = f'首个符合「{redemption_slots_label(slots)}」的可用时段', ''
    if exceptions:
        lines.append('已计入单日安排：' + redemption_exceptions_label(exceptions) + '。')
        available, redemption_slot = '合并固定安排与单日调整后的首个可用时段', ''
    lines.append(f'按 {start_label} 提交并正常受理、在{available}{redemption_slot}申请普通赎回计算。'
                 '条款给出到账上限，实际入账可能更早。用钱日取到账上限的下一个自然日。')
    lines.extend(detail for _, _, detail in known)
    for reason, names in unknown.items():
        lines.append('到账日期待核实 · ' + '、'.join(names) + '。' + reason)
    for reason, names in blocked.items():
        lines.append('只改日期仍有其他限制 · ' + '、'.join(names) + '。' + reason)
    decline = '结束本次推算' if reference.get('catalog_timing') else '保持原日期'
    if dates:
        lines.append(f'若按最早日期筛选，请回复「确认改到{dates[0]}」。也可以选其他日期，或回复「{decline}」。')
    else:
        lines.append(f'目前没有可据此安排的用钱日。你可以回复「{decline}」，或提出自己的新日期。')
    if stamp is None:
        lines.append('如果已经知道几点能申购，可以说「我今天下午四点半能买」，逐款核对截止时间。')
    updated = {k:v for k,v in reference.items() if k!='before_adjustment'}
    updated['spending_request'] = {k:v for k,v in committed.items() if k!='asking'}
    updated['date_preview'] = {'day':day.isoformat(), 'dates':dates, 'codes':list(codes)}
    if purchase_at:
        updated['date_preview']['purchase_at'] = purchase_at
    if redeem_time or slots:
        updated['date_preview']['redeem_time'] = redeem_time
        updated['date_preview']['constraints'] = constraints
    return reply(updated, '\n'.join(lines))


def preview_reply(message, reference, parse_date):
    """Return a proposed date for re-screening only after explicit confirmation."""
    state = reference['date_preview']
    if message in ('保持原日期','保留原安排','保持现有条件','保持原条件','不改','不改了','先不改','不改日期','暂不调整','不调整','取消改期','取消','算了','结束本次推算'):
        if reference.get('catalog_timing'):
            plan = '赎回' if 'redeem_time' in state else '申购'
            return reply({}, f'已结束本次{plan}时间推算。', 'COMPLETED')
        kept = {k:v for k,v in reference.items() if k not in ('date_preview','before_adjustment')}
        old = reference.get('before_adjustment') or reference['spending_request']
        kept['spending_request'] = {k:v for k,v in old.items() if k!='asking'}
        response = '已保留原赎回安排和上次筛选结果。' if state.get('exception_date') else '已保留原用钱日期和上次筛选结果。'
        return reply(kept, response, 'COMPLETED')
    if state.get('awaiting_time'):
        return reply(reference, '请先说明计划申购的日期和北京时间，例如「今天16:30能买」。')
    if state.get('exception_question'):
        return reply(reference, state['exception_question']['prompt'])
    if state.get('needs_restatement'):
        return reply(reference, '请先完整重述用钱日期、工作日可赎回时刻和其他必须满足的条件，再确认筛选。')
    if prompt := _missing_clock(state.get('constraints', {}).get('redeem_slots', [])):
        return reply(reference, prompt)
    selected = state.get('selected')
    if message == '确认赎回安排' and _editing_schedule(reference, state):
        return selected
    choosing = {**reference, 'date_preview':{k:v for k,v in state.items() if k!='selected'}}
    confirm = re.fullmatch(r'(?:我)?(?:确认|确定)(?:改期|重筛|重新筛选|重新推荐|按这个日期(?:重筛|重新推荐)?)?', message)
    if confirm or message in ('好','好的','可以','同意','就这天','就这个日期','按这个日期'):
        return selected or reply(reference, '请先选定一个具体用钱日期，再按该日期重新筛选。')
    if message in ('最早的','选最早的','就最早那天','确认最早日期'):
        if not state['dates']:
            return reply(reference, '当前没有已核实的可选日期。你可以保留原日期。')
        selected = state['dates'][0]
        if message=='确认最早日期':
            return selected
    else:
        match = re.fullmatch(r'(?:那就|我)?(确认|确定|就定在|就按)?[，, ]*(?:选|按)?(.+?)(重新筛选|重新推荐|重筛)?', message)
        if not match:
            return None
        text = match[2].rstrip('？?').removesuffix('可以吗')
        if re.fullmatch(r'[0-9一二三四五六七八九十]{1,3}', text):
            text += '号'
        anchor = selected or (state['dates'][0] if state['dates'] else reference['spending_request'].get('month'))
        try:
            selected = parse_date(text, date.fromisoformat(state['day']), anchor).get('need_on')
        except (ValueError, OverflowError):
            return reply(choosing, '请核对年月日，或回复「保持原日期」。')
        if not selected:
            if re.search(r'日期|[日号]|确认|不确定|再想想', message) and not re.search(r'为什么|依据|条款|预算', message):
                return reply(choosing, '请给出具体用钱日期，或回复「保持原日期」。')
            return None
        if (match[1] or match[3]) and not message.endswith(('？','?','吗')):
            return selected
    updated = {**reference, 'date_preview':{**state,'selected':selected}}
    timing = f"按 {state['purchase_at'].replace('T',' ')}（北京时间）申购，" if state.get('purchase_at') else ''
    decline = '结束本次推算' if reference.get('catalog_timing') else '保持原日期'
    return reply(updated, f'{timing}你选的是 {selected}。确认本次用钱日期为这一天，再按你的需求筛选吗？'
                 f'可以回复「确认改到{selected}」或「{decline}」。')


def date_replies(state):
    ref = state.get('wealth_reference') or {}
    preview = ref.get('date_preview')
    if (not preview or state.get('intent') != 'WEALTH_EXPLANATION' or state.get('status') != 'NEEDS_CLARIFICATION'
            or ref.get('owner') != [state.get('user_id'), state.get('account_id')]):
        return []
    if _editing_schedule(ref, preview):
        return ['确认赎回安排','保留原安排']
    choices = (['确认改到'+preview['selected']] if preview.get('selected')
               else ['选'+d for d in preview['dates']])
    return [*choices,'结束本次推算' if ref.get('catalog_timing') else '保持原日期']

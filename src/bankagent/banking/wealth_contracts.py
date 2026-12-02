"""Reviewed, share-specific contract passages and fixed-date comparisons."""
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from importlib.resources import files


CONTRACTS = json.loads(files('bankagent.banking.data').joinpath('wealth_contracts.json').read_text('utf-8'))
CATALOG_ADDITIONS = json.loads(files('bankagent.banking.data').joinpath('wealth_catalog_additions.json').read_text('utf-8'))
for code, record in CATALOG_ADDITIONS.items():
    if (code in CONTRACTS or record['product']['code'] != code or
            record['product']['source'] != record['contract']['source']):
        raise ValueError(f'产品份额或条款来源冲突：{code}')
    CONTRACTS[code] = record['contract']
TOPICS = {
    'risk': ('风险', '评级', '稳健', '安全', '亏', '保本', '波动', '本金'),
    'fees': ('费用', '收费', '费率', '手续费', '成本', '便宜', '贵', '扣费', '划算'),
    'holding': ('持有', '锁定', '封闭', '灵活', '多久', '到期', '流动性'),
    'minimum': ('门槛', '起购', '起投', '多少钱能买', '起点', '预算', '最低金额'),
    'application': ('申请', '申购', '赎回', '截止', '几点', '周五', '周末', '确认', '受理'),
    'cash': ('到账', '到帐', '取出', '用钱', '能用', '周末', '大额支出', '划付', '拿到', '取用'),
}


def contract_for(product):
    contract = CONTRACTS.get(product['code'])
    if contract and contract['source'] == product.get('source'):
        return contract
    return None


def retrieve_passages(product, question, defaults=()):
    """Search one exact share and source version; prefer explicit topics to ranking defaults."""
    contract = contract_for(product)
    if not contract:
        return {}
    hits = [topic for topic, words in TOPICS.items() if any(word in question for word in words)]
    return {topic: contract['passages'][topic] for topic in hits or defaults}


def lookup_terms(product, question):
    contract = contract_for(product)
    if contract is None:
        return '此份额的渠道条款尚待核实。'
    question = question.replace('星期五', '周五').replace('礼拜五', '周五').replace('星期六', '周末').replace('周六', '周末')
    matches = retrieve_passages(product, question)
    if not matches:
        return '当前可查询风险、费用、起购门槛、持有期、申赎时间和到账规则。'
    lines = [f"{contract['channel']}代销 · {product['code']} · {contract['version_label']} {contract['version']}"]
    if '周五' in question and '周末' in question and '赎回' in question:
        if contract.get('cash_days_after_confirmation') is None:
            lines.append('缺少该渠道到个人账户的到账时限，不能确定周末是否可用。管理人划款不等于个人实际到账。')
        elif contract.get('confirmation_days', 0) > 0:
            lines.append('按普通赎回规则，周五提交后需等后续交易日确认，因此不能按当周周末已经到账安排支出。'
                         '下班后的具体时刻不改变这一结论；若要计算后续哪天可用，还需明确申请日期和时刻。')
        else:
            lines.append('仅凭当前资料不能确定周末是否可用，需核对具体申请日期、时刻及渠道到账安排。')
        lines.append('申请提交、份额确认、管理人划款与个人实际到账是不同阶段。以下为普通赎回条款，不代表实际入账状态。')
    lines.extend(f"{p['locator']}　{p['text']}" for p in matches.values())
    return '\n'.join(lines)


# 2026 exchange notices: SSE 上证公告〔2025〕45号 and SZSE 深证会〔2025〕481号.
_CLOSURES = ((101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007))
_DAY = timedelta(days=1)


def _is_open(day):
    key = day.month * 100 + day.day
    return day.weekday() < 5 and not any(first <= key <= last for first, last in _CLOSURES)


def _market_day(day, step=1):
    while day.year == 2026:
        if _is_open(day):
            return day
        day += step * _DAY
    raise ValueError('交易日历未覆盖所需日期')


def _advance_market_days(start, count):
    step = 1 if count >= 0 else -1
    for _ in range(abs(count)):
        start = _market_day(start + step * _DAY, step)
    return start


@dataclass(frozen=True)
class RedemptionPath:
    application: date
    subscribed: date
    redemption: date
    effective_redemption: date
    confirmed: date
    cash_by: date | None
    clock: time | None = None


@dataclass(frozen=True)
class CashWindow:
    before_cutoff: RedemptionPath | None
    after_cutoff: RedemptionPath | None
    unknown: str
    cutoff_note: str = ''

    @property
    def spend_on(self):
        if not self.unknown:
            return self.after_cutoff.cash_by + _DAY
        return None


_WEEKDAYS = tuple('周' + name for name in '一二三四五六日')


def redemption_days_label(days):
    return '、'.join(days) if days else '交易日'


def redemption_slots_label(slots):
    return '、'.join(f"{s['day']} {s['time'] or '时刻待定'}" for s in slots)


def redemption_exceptions_label(exceptions):
    return '、'.join(f'{day} {clock or "全天没空"}' for day, clock in sorted(exceptions.items()))


def _redemption_options(days, clock, slots, exceptions):
    # A dated change masks every original slot on that date, including exact-date slots.
    masked = frozenset(exceptions or ())
    if slots:
        options = [([] if s['day'] == '交易日' else [s['day']],
                    time.fromisoformat(s['time']) if s['time'] else None, masked) for s in slots]
    else:
        options = [(days, clock, masked)]
    for day, replacement in sorted((exceptions or {}).items()):
        if replacement is not None:
            options.append(([day], time.fromisoformat(replacement), frozenset()))
    return options


def _available_days(start, days, end=None, masked=()):
    """Explicit availability concerns submission dates. Workday-only plans skip closures."""
    if days and all(d not in _WEEKDAYS for d in days):
        last = date.fromisoformat(max(days))
        end = min(end, last) if end else last
    while end is None or start <= end:
        if start.year != 2026:
            raise ValueError('交易日历未覆盖所需日期')
        available = (_WEEKDAYS[start.weekday()] in days or start.isoformat() in days) if days else _is_open(start)
        if available and start.isoformat() not in masked:
            yield start
        start += _DAY


def _unverified_availability(start, end, days, masked):
    # Calendar dates and weekdays are known even when exchange opening days are not.
    while start <= end:
        label = start.isoformat()
        possible = (_WEEKDAYS[start.weekday()] in days or label in days) if days else start.weekday() < 5
        if possible and label not in masked:
            return True
        start += _DAY
    return False


def _subscription(start, contract):
    application = _market_day(start)
    return application, _advance_market_days(application, contract['confirmation_days'])


def _redeem_on(application, subscribed, redemption, contract, clock):
    roll = _redemption_roll(contract, clock)
    effective = _advance_market_days(redemption, roll) if _is_open(redemption) else _market_day(redemption)
    confirmed = _advance_market_days(effective, contract['confirmation_days'])
    cash_by = None
    if contract['cash_days_after_confirmation'] is not None:
        try:
            cash_by = _advance_market_days(confirmed, contract['cash_days_after_confirmation'])
        except ValueError:
            pass  # The confirmation is known even if the payout crosses the calendar boundary.
    return RedemptionPath(application, subscribed, redemption, effective, confirmed, cash_by, clock)


def _redemption_path(start, hold_days, contract, options):
    try:
        application, subscribed = _subscription(start, contract)
        unlocked = subscribed + timedelta(days=hold_days)
    except ValueError:
        return None
    paths = []
    for days, clock, masked in options:
        try:
            submit = next(_available_days(unlocked, days, masked=masked), None)
            if submit:
                paths.append(_redeem_on(application, subscribed, submit, contract, clock))
        except ValueError:
            continue
    return min(paths, key=lambda p: (not _is_open(p.redemption) and contract.get('closed_day_redemption') != 'next_open',
                                     p.cash_by or date.max, p.redemption, p.clock or time.min), default=None)


def _timed_application(day, purchase_time, contract):
    cutoff = contract.get('subscription_cutoff')
    if not cutoff:
        return None, '该渠道的申购截止时间待核实'
    clock = purchase_time.strftime('%H:%M')
    try:
        opened = _market_day(day)
    except ValueError:
        return None, f'条款申购截止 {cutoff}，该日是否开放待核实'
    if opened != day:
        return opened, f'{day} 休市，申购顺延至 {opened} 受理'
    if purchase_time < time.fromisoformat(cutoff):
        return day, f'{clock} 赶上 {cutoff} 申购截止，{day} 受理'
    note = f'{clock} 已到或超过 {cutoff} 申购截止'
    try:
        following = _market_day(day + _DAY)
    except ValueError:
        return None, note + '，下一开放日待核实'
    return following, note + f'，顺延至 {following} 受理'


def _redemption_roll(contract, redeem_time):
    cutoff = contract.get('redemption_cutoff')
    return int(bool(redeem_time and cutoff and redeem_time >= time.fromisoformat(cutoff)))


def _application_window(day, purchase_time, contract):
    if purchase_time is None:
        return day, day + _DAY, ''
    effective, note = _timed_application(day, purchase_time, contract)
    if not contract.get('subscription_cutoff'):
        return day, day + _DAY, note
    return effective, effective, note


def ordinary_cash_window(product, day, purchase_time: time | None = None, redeem_time: time | None = None,
                         redeem_days=None, redeem_slots=None, redeem_exceptions=None):
    contract = contract_for(product)
    if not contract or day < date.fromisoformat(contract['version']):
        return CashWindow(None, None, '缺少适用于该日期和份额的渠道条款，个人到账日期待核实。')
    early, late, cutoff_note = _application_window(day, purchase_time, contract)
    options = _redemption_options(redeem_days, redeem_time, redeem_slots, redeem_exceptions)
    if (redeem_slots or redeem_exceptions) and any(clock is None for _, clock, _ in options):
        return CashWindow(None, None, '还需确认每个赎回时段的北京时间。', cutoff_note)
    before = _redemption_path(early, product['hold_days'], contract, options) if early else None
    after = before if late == early else _redemption_path(late, product['hold_days'], contract, options)
    unknown = ''
    if contract['cash_days_after_confirmation'] is None:
        unknown = contract['passages']['cash']['text']
    elif purchase_time is not None and not contract.get('subscription_cutoff'):
        unknown = '尚不能核实该时刻对应的有效申购日。'
    elif not (before and before.cash_by and after and after.cash_by):
        unknown = ('在已核实的2026年交易日历和指定赎回日期内，未找到可核实到账上限的机会。'
                   if redeem_days or redeem_slots else '核验的沪深交易日历仅覆盖2026年，本次到账区间待核实。')
    if (redeem_time or redeem_slots) and not contract.get('redemption_cutoff'):
        unknown = '该份额的渠道赎回截止时间待核实。' + unknown
    if (redeem_days or redeem_slots or redeem_exceptions) and contract.get('closed_day_redemption') != 'next_open' and any(
            path and not _is_open(path.redemption) for path in (before, after)):
        unknown = '休市日提交普通赎回的渠道受理规则待核实。' + unknown
    return CashWindow(before, after, unknown, cutoff_note)


def assess_deadline(product, day, deadline, purchase_time: time | None = None, redeem_time: time | None = None,
                    redeem_days=None, redeem_slots=None, redeem_exceptions=None):
    """Compare the day before spending with the normal contract window, not an execution promise."""
    if deadline <= day:
        return 'excluded', '用钱日期已到或早于本次申购日期。'
    contract = contract_for(product)
    if (redeem_days or redeem_slots or redeem_exceptions) and contract and day >= date.fromisoformat(contract['version']):
        options = _redemption_options(redeem_days, redeem_time, redeem_slots, redeem_exceptions)
        status, reason = _restricted_deadline(product, contract, day, deadline, purchase_time, options)
        if redeem_exceptions:
            reason = f'本次单日安排为{redemption_exceptions_label(redeem_exceptions)}。' + reason
        return status, reason
    window = ordinary_cash_window(product, day, purchase_time, redeem_time)
    if not contract or day < date.fromisoformat(contract['version']):
        return 'review', window.unknown
    citation = f"{contract['channel']}代销文件（{contract['version']}，{contract['passages']['cash']['locator']}）"
    timing = window.cutoff_note + '。' if window.cutoff_note else ''
    if redeem_time:
        timing += _latest_redemption_note(contract, deadline, redeem_time)
        first = window.before_cutoff
        if first:
            timing += f'按最早申购情形，首个可提交赎回日为 {first.redemption}。'
    if product['hold_days'] and (deadline - day).days <= product['hold_days']:
        holding = contract['passages']['holding']['locator']
        return 'excluded', (f"{contract['channel']}代销文件（{contract['version']}，{holding}）规定最低持有"
                            f"{product['hold_days']}天。{timing}从 {day} 到 {deadline} 只有{(deadline-day).days}天，"
                            "即使申购当天开始计时，也赶不上支出日前到账。")
    if window.before_cutoff and (contract['cash_days_after_confirmation'] is not None or product['hold_days']):
        earliest = window.before_cutoff.confirmed
        if earliest >= deadline:
            application = contract['passages']['application']['locator']
            entry = timing or '即使赶上申购截止，'
            return 'excluded', (f"{contract['channel']}代销文件（{contract['version']}，{application}）："
                                f'{entry}持满后立即申请普通赎回，最早也要到 '
                                f'{earliest} 才确认赎回，赶不上 {deadline} 支出日前到账的要求。')
    if window.unknown:
        return 'review', citation + timing + window.unknown
    early_end, late_end = window.before_cutoff.cash_by, window.after_cutoff.cash_by
    bounds = str(early_end) if early_end == late_end else f'{early_end} 或 {late_end}（取决于申购是否赶上截止时间）'
    submit = f'按工作日 {redeem_time:%H:%M} 申请' if redeem_time else '截止前申请'
    reason = (f'{citation}：{timing}假设正常受理、持满后首个可赎回交易日{submit}，'
              f'普通赎回到账区间的末日为 {bounds}。')
    if late_end >= deadline:
        return 'review', reason + f'未能覆盖 {deadline} 之前到账的要求。'
    return 'matched', reason + f'按该版本正常条款可在 {deadline} 支出日前到账，实际以渠道提示为准。'


_CALENDAR_NOTE = '所需日期超出已核实的2026年交易日历，最后机会待核实。'


def _restricted_deadline(product, contract, day, deadline, purchase_time, options):
    pages = '、'.join(dict.fromkeys(contract['passages'][p]['locator'] for p in ('holding','application','cash')))
    prefix = f"{contract['channel']}（{contract['version']}，{pages}）。"
    if any(clock is None for _, clock, _ in options):
        return 'review', prefix + '还需确认可提交赎回的北京时间。'
    early, late, buy_note = _application_window(day, purchase_time, contract)
    if buy_note:
        prefix += buy_note + '。'
    holding = timedelta(days=product['hold_days'])
    if day + holding >= deadline:
        return 'excluded', prefix + f"最低持有{holding.days}天，即使从申购当天算起，支出日前也无法赎回。"
    if not early:
        return 'review', prefix + _CALENDAR_NOTE
    try:
        application, subscribed = _subscription(early, contract)
        unlocked = subscribed + holding
        confirmed_unlock = _subscription(late, contract)[1] + holding if early != late else unlocked
    except ValueError:
        return 'review', prefix + _CALENDAR_NOTE
    prefix += f'最早 {unlocked} 满足持有条件。'
    if confirmed_unlock != unlocked:
        prefix += f'若错过申购截止，则为 {confirmed_unlock}。'
    details, matched = [], []
    outcome = 'excluded'
    for days, clock, masked in options:
        try:
            end = deadline - _DAY
            calendar_end = date(2026, 12, 31)
            available = list(_available_days(day, days, min(end, calendar_end), masked))
            status, reason, latest = _last_opportunity(contract, available, clock, deadline, application, subscribed,
                                                       unlocked, confirmed_unlock, purchase_time)
            if _unverified_availability(max(unlocked, calendar_end + _DAY), end, days, masked):
                if status == 'excluded':
                    status, reason = 'review', ''
                reason += '跨年后是否还有可用的赎回机会，需核实后续交易日历。'
        except ValueError:
            status, reason, latest = 'review', _CALENDAR_NOTE, None
        details.append(f'{redemption_days_label(days)} {clock:%H:%M} · {reason}')
        if latest:
            matched.append(latest)
        elif status == 'review':
            outcome = 'review'
    if matched:
        outcome = 'matched'
        if len(options) > 1:
            prefix = f'比较所有时段，最后一次可核实按时到账的机会是 {max(matched):%Y-%m-%d %H:%M}。' + prefix
    return outcome, prefix + '\n' + '\n'.join(details)


def _last_opportunity(contract, available, clock, deadline, application, subscribed, unlocked, confirmed_unlock, purchase_time):
    prefix = ''
    locked = [slot for slot in available if slot < unlocked]
    if locked:
        prefix += f'{locked[-1]} 虽然有空，那天份额尚不可赎回。'
    slots = [slot for slot in available if slot >= unlocked]
    if not slots:
        return 'excluded', prefix + f'从可赎回日起到 {deadline} 支出日前，没有与你指定日期重合的提交机会。', None
    cutoff = contract.get('redemption_cutoff')
    roll = _redemption_roll(contract, clock)
    if cutoff:
        relation = '已到或超过' if roll else '早于'
        prefix += f'{clock:%H:%M} {relation} {cutoff} 赎回截止。'
    uncertain = ''
    later = ''
    for submit in reversed(slots):
        try:
            path = _redeem_on(application, subscribed, submit, contract, clock)
        except ValueError:
            uncertain = _CALENDAR_NOTE
            continue
        if path.confirmed >= deadline:
            later = (f'{submit} {clock:%H:%M} 提交，最快按 {path.effective_redemption} 的申请受理，'
                     f'{path.confirmed} 才确认，已赶不上支出。')
            continue
        closed = not _is_open(submit)
        if closed and contract.get('closed_day_redemption') != 'next_open':
            uncertain = f'{submit} 休市，该渠道是否接受休市日提交的普通赎回待核实。'
            continue
        if not cutoff or contract['cash_days_after_confirmation'] is None:
            uncertain = f'{submit} {clock:%H:%M} 有空提交，但渠道赎回截止时间或个人到账上限待核实。'
            continue
        rollover = '当天休市，按条款顺延，' if closed else ''
        schedule = (f'{submit} {clock:%H:%M} 提交，{rollover}{path.effective_redemption} 计为有效申请日，'
                    f'{path.confirmed} 确认')
        if path.cash_by is None:
            uncertain = schedule + '，到账上限超出已核实日历。'
        elif path.cash_by >= deadline:
            uncertain = schedule + f'，到账上限为 {path.cash_by}，可能早到，无法确认能在支出前用钱。'
        elif submit < confirmed_unlock or (purchase_time and not contract.get('subscription_cutoff')):
            uncertain = schedule + f'，最迟 {path.cash_by} 到账，但该机会取决于实际申购受理日。'
        else:
            return 'matched', (prefix + '最后一次可核实按时到账的机会是 ' + schedule
                               + f'，最迟 {path.cash_by} 到账。' + (uncertain or later)), datetime.combine(submit, clock)
    if uncertain:
        return 'review', prefix + uncertain, None
    return 'excluded', prefix + later, None


def _latest_redemption_note(contract, deadline, redeem_time):
    """Invert the ordinary settlement chain independently of whether this lot is unlocked."""
    cutoff = contract.get('redemption_cutoff')
    lag = contract['cash_days_after_confirmation']
    if not cutoff or lag is None:
        return '缺少已核实的渠道赎回截止时间或个人到账上限，无法倒推最晚申请日。'
    roll = _redemption_roll(contract, redeem_time)
    try:
        cash = _market_day(deadline - _DAY, -1)
        confirmation = _advance_market_days(cash, -lag)
        effective = _advance_market_days(confirmation, -contract['confirmation_days'])
        submit = _advance_market_days(effective, -roll)
    except ValueError:
        return '倒推所需日期超出已核实的2026年交易日历，最晚申请日待核实。'
    cutoff_rule = '已到或超过' if roll else '早于'
    locator = contract['passages']['application']['locator']
    return (f'按{locator}，{redeem_time:%H:%M} {cutoff_rule} {cutoff} 赎回截止。要覆盖用钱日，'
            f'须最晚 {submit} {redeem_time:%H:%M} 提交普通赎回，{effective} 计为有效申请日，'
            f'{confirmation} 确认，最迟 {cash} 到账。')

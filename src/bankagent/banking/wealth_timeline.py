"""Expose dated nodes from the existing contract calculator; never parse prose."""
from datetime import date, timedelta
from bankagent.banking.wealth_contracts import (
    contract_for, ordinary_cash_window, _redemption_options, _available_days,
    _last_opportunity, _redeem_on,
)


def build_timeline(product, day, deadline, assessment, purchase_time=None, redeem_time=None,
                   redeem_days=None, redeem_slots=None, redeem_exceptions=None):
    doc = contract_for(product)
    result = {'deadline': deadline.isoformat(), 'status': assessment[0], 'reason': assessment[1],
              'source': doc['source'] if doc else None, 'version': doc['version'] if doc else None,
              'channel': doc['channel'] if doc else None, 'paths': [], 'unknown': ''}
    window = ordinary_cash_window(product, day, purchase_time, redeem_time,
                                  redeem_days, redeem_slots, redeem_exceptions)
    result['note'] = window.cutoff_note or '未指定申购时刻，展示既有算法的不同受理情形。'
    if window.unknown:
        result['unknown'] = window.unknown
        return result

    def append_path(label, path):
        dates = [('purchase', '计划申购', day), ('application', '申购有效申请', path.application),
                 ('subscribed', '申购确认', path.subscribed),
                 ('unlocked', '满足持有条件', path.subscribed + timedelta(days=product['hold_days'])),
                 ('redemption', '提交赎回' + (f' {path.clock:%H:%M}' if path.clock else '（截止前）'), path.redemption),
                 ('effective', '赎回有效申请', path.effective_redemption),
                 ('confirmed', '赎回确认', path.confirmed), ('cash_by', '条款到账上限', path.cash_by)]
        result['paths'].append({'label': label,
            'nodes': [{'key': key, 'label': title, 'date': value.isoformat()} for key, title, value in dates],
            'spend_on': (path.cash_by + timedelta(days=1)).isoformat()})

    append_path('尽早赎回 · 申购受理情形一', window.before_cutoff)
    if window.after_cutoff != window.before_cutoff:
        append_path('尽早赎回 · 申购受理情形二', window.after_cutoff)
    else:
        result['paths'][0]['label'] = '按计划申购后尽早赎回'
    # Use the same last-opportunity search, including dated exceptions and cutoffs.
    options = _redemption_options(redeem_days, redeem_time, redeem_slots, redeem_exceptions)
    if assessment[0] == 'matched' and all(clock is not None for _, clock, _ in options):
        base = window.after_cutoff
        unlocked = base.subscribed + timedelta(days=product['hold_days'])
        choices = []
        for days, clock, masked in options:
            available = list(_available_days(day, days, min(deadline - timedelta(days=1), date(2026, 12, 31)), masked))
            _, _, latest = _last_opportunity(doc, available, clock, deadline, base.application,
                                            base.subscribed, unlocked, unlocked, purchase_time)
            if latest:
                choices.append(latest)
        if choices:
            latest = max(choices)
            path = _redeem_on(base.application, base.subscribed, latest.date(), doc, latest.time())
            append_path('最后可核实的赎回机会 · 按较晚申购受理', path)
    return result

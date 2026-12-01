from datetime import date, time

import pytest

from bankagent.agent.wealth_purchase_time import dated_edits
from bankagent.banking.wealth_contracts import assess_deadline, ordinary_cash_window
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm
from test_wealth_redemption_days import CASH, NEED, SEVEN, START
from test_wealth_redemption_slots import BUY, PAIR, PLAN
from test_wealth_request import client, message


DAY = '2026-12-08'


@pytest.mark.parametrize('phrase', [
    '我12月12日要用钱', '12月8日不能提前赎回', '12月8日帮我赎回', '12月8日取消赎回订单',
])
def test_spending_dates_and_orders_are_not_availability_changes(phrase):
    assert dated_edits(phrase) == ([], phrase)


def test_override_masks_every_slot_on_that_day_and_only_that_day():
    overlapping = [*PAIR, {'day': DAY, 'time': '13:30'}]
    def assess(when, clock):
        return assess_deadline(SEVEN, START, when, BUY, redeem_slots=overlapping, redeem_exceptions={DAY:clock})
    status, why = assess(NEED, '14:59')
    assert status == 'matched' and '机会是 2026-12-08 14:59。' in why
    status, why = assess(NEED, '15:00')
    assert status == 'review' and '到账上限为 2026-12-14' in why
    assert assess(NEED, None)[0] == 'excluded'
    assert '机会是 2026-12-15 14:30。' in assess(date(2026,12,19), None)[1]


def test_earliest_spend_and_workday_schedule_honor_skipped_dates():
    skip_friday = {'2026-12-04':None}
    window = ordinary_cash_window(CASH, START, BUY, redeem_slots=PAIR, redeem_exceptions=skip_friday)
    assert window.after_cutoff.redemption == date(2026,12,8)
    assert window.spend_on == date(2026,12,11)
    status, why = assess_deadline(CASH, START, NEED, BUY, time(14,30), redeem_exceptions={'2026-12-09':None})
    assert status == 'matched' and '机会是 2026-12-08 14:30 提交' in why


def test_change_cancel_and_restore_recompute_receipt_and_explanation(tmp_path, monkeypatch, original_wealth_catalog):
    from bankagent.banking import wealth
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月12日要用钱，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        ask('我今天16:30能买')
        ask(PLAN)
        base = result(ask('确认'))['data']
        original = [r['product_code'] for r in base['recommendations'] if r['eligible']]
        assert original == [SEVEN['code'], CASH['code']]
        with monkeypatch.context() as guard:
            guard.setattr(wealth,'rank_screened',lambda *a,**kw:pytest.fail('ranked before confirmation'))
            moved = ask('12月8日要到16:30才有空赎回')
            assert not any(k=='card' for k,_ in moved)
            assert all(s in message(moved) for s in ('机会是 2026-12-08 16:30','到账上限为 2026-12-14','按条款可按时到账 1 款'))
            skipped = ask('那天没空')
            assert '机会是 2026-12-04 16:30' in message(skipped)
            assert '最迟 2026-12-09 到账' in message(skipped)
            assert '已保留原赎回安排' in message(ask('保留原安排'))
        assert '机会是 2026-12-08 14:30' in message(ask('为什么推荐第一款？'))
        ask('把12月8日的赎回时间改为下午四点半')
        confirmed = result(ask('确认赎回安排'))['data']
        assert confirmed['redeem_exceptions'] == {DAY:'16:30'} and confirmed['redeem_slots'] == PAIR
        assert [r['product_code'] for r in confirmed['recommendations'] if r['eligible']] == [CASH['code']]
        assert '本次单日安排为2026-12-08 16:30' in message(ask('为什么推荐第一款？'))
        assert result(ask('改成流动性优先'))['data']['redeem_exceptions'] == {DAY:'16:30'}
        ask('12月8日全天没空')
        assert result(ask('确认'))['data']['redeem_exceptions'] == {DAY:None}
        restored = ask('12月8日恢复原安排')
        assert '已恢复原赎回安排' in message(restored) and '按条款可按时到账 2 款' in message(restored)
        assert not result(ask('确认'))['data'].get('redeem_exceptions')
        assert not c.get('/bank/wealth',headers=auth).json()['data']['orders']


def test_followup_fills_only_missing_field_and_preserves_other_edits(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        first = chat(c,auth,message=PLAN+'，但12月4日没空，12月8日改到四点半')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '2026-12-08 当天改为几点' in message(first)
        assert '当天改为几点' in message(ask('确认'))
        clarified = message(ask('那天只有下午四点半有空'))
        assert all(s in clarified for s in ('周二 14:30','周五 16:30','2026-12-04 全天没空','2026-12-08 16:30','用钱日 2026-12-12'))
        ask('结束本次推算')
        ask(PLAN)
        assert '单独调整哪一天' in message(ask('那天没空'))
        assert '单独调整哪一天' in message(ask('确认改到12月12日'))
        assert '单独调整哪一天' in message(ask('2026-02-30'))
        filled = message(ask('12月8日'))
        assert '用钱日 2026-12-12' in filled and '2026-12-08 全天没空' in filled
        ask('12月8日改为25:00，12月11日没空')
        assert '当天改为几点' in message(ask('确认'))
        corrected = message(ask('下午两点半'))
        assert '2026-12-08 14:30' in corrected and '2026-12-11 全天没空' in corrected

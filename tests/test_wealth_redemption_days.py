from datetime import date, time

import pytest

from bankagent.agent.wealth_purchase_time import redemption_days, redemption_slot
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import assess_deadline, ordinary_cash_window
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm
from test_wealth_request import client, message


START = date(2026, 11, 30)
NEED = date(2026, 12, 12)
LATE = time(16, 30)
CASH = PRODUCT_BY_CODE['5811323020']
SEVEN = PRODUCT_BY_CODE['5811225439']


@pytest.mark.parametrize(('phrase','expected'), [
    ('只有星期五下午四点半有空赎回', ['周五']),
    ('我只有周三和周五16:30能赎回', ['周三','周五']),
    ('只有12月4日、12月8日16:30能赎回', ['2026-12-04','2026-12-08']),
    ('只有下周五16:30可以赎回', ['2026-12-11']),
    ('只有本周五16:30可以赎回', ['2026-12-04']),
])
def test_distinct_recurring_and_one_off_days(phrase, expected):
    label, _, rest = redemption_slot('我12月12日要用钱，'+phrase)
    assert rest == '我12月12日要用钱'
    assert redemption_days(label, START) == expected


def test_last_opportunity_accounts_for_holding_and_later_rejected_slot():
    outcome, reason = assess_deadline(CASH,START,NEED,LATE,LATE,['周五'])
    assert outcome == 'matched'
    assert all(s in reason for s in ('机会是 2026-12-04 16:30','2026-12-07 计为有效申请日',
                                     '2026-12-08 确认','最迟 2026-12-09 到账','2026-12-11 16:30'))
    outcome, reason = assess_deadline(SEVEN,START,NEED,LATE,LATE,['周五'])
    assert outcome == 'excluded'
    assert all(s in reason for s in ('2026-12-04 虽然有空','2026-12-08 满足持有条件','2026-12-15 才确认'))
    assert assess_deadline(CASH,START,NEED,LATE,LATE,['2026-12-11'])[0]=='excluded'
    assert assess_deadline(SEVEN,START,NEED,None,time(14,59),['2026-12-08'])[0]=='review'
    assert assess_deadline(SEVEN,START,NEED,LATE,time(15),['2026-12-08'])[0]=='review'
    assert assess_deadline(SEVEN,START,NEED,LATE,time(14,59),['2026-12-08'])[0]=='matched'
    outcome, reason = assess_deadline(CASH,START,NEED,LATE,LATE,['2026-12-04','2026-12-08','2026-12-11'])
    assert outcome=='matched' and '机会是 2026-12-08 16:30' in reason


def test_holiday_submission_follows_share_terms_and_rolls_only_once():
    start, target = date(2026,9,15), date(2026,10,13)
    status, reason = assess_deadline(CASH,start,target,LATE,LATE,['周五'])
    assert status=='matched'
    assert all(x in reason for x in ('机会是 2026-10-02 16:30','当天休市','2026-10-08 计为有效申请日',
                                     '2026-10-09 确认','最迟 2026-10-12 到账'))
    window = ordinary_cash_window(CASH,start,LATE,LATE,['2026-10-02'])
    assert window.spend_on == target
    assert ordinary_cash_window(CASH,START,LATE,LATE,['2026-11-30']).spend_on is None
    status, reason = assess_deadline(PRODUCT_BY_CODE['2119987003A'],START,NEED,LATE,LATE,['2026-12-05'])
    assert status=='review' and '休市日提交' in reason
    status, reason = assess_deadline(CASH,START,date(2027,1,9),LATE,LATE,['周五'])
    assert status == 'matched'
    assert '机会是 2026-12-25 16:30' in reason and '最迟 2026-12-30 到账' in reason
    assert '跨年后' in reason and '核实后续交易日历' in reason
    status, reason = assess_deadline(CASH, START, date(2027,1,9), LATE, LATE, ['2027-01-08'])
    assert status == 'review' and '日历' in reason


def test_chat_preview_confirm_rerank_and_cancel_keep_same_days(tmp_path, monkeypatch, original_wealth_catalog):
    from bankagent.banking import wealth
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月12日要用钱，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        ask('我今天16:30能买')
        with monkeypatch.context() as guard:
            guard.setattr(wealth,'rank_screened',lambda *a, **kw:pytest.fail('preview ranked products'))
            proposal = ask('我12月12日要用钱，只有周五下午四点半有空赎回')
            assert not any(k=='card' for k,_ in proposal)
            assert all(t in message(proposal) for t in ('按条款可按时到账 1 款','待核实 1 款','确定来不及到账 8 款'))
        data = result(ask('确认'))['data']
        assert data['redeem_days']==['周五'] and data['redeem_time']=='16:30'
        assert [r['product_code'] for r in data['recommendations'] if r['eligible']]==[CASH['code']]
        assert '机会是 2026-12-04 16:30' in message(ask('为什么推荐第一款？'))
        assert '最早可安排 2026-12-10 用钱' in message(ask('最早几号能用上这笔钱'))
        ask('保持原日期')
        assert result(ask('改成流动性优先'))['data']['redeem_days']==['周五']
        assert '机会是 2026-12-08 14:59' in message(ask('改成只有12月8日14:59'))
        ask('保持原日期')
        assert '机会是 2026-12-04 16:30' in message(ask('最晚哪天申请赎回？'))
        ask('工作日14:59可以赎回')
        relaxed = result(ask('确认'))['data']
        assert not relaxed.get('redeem_days') and sum(r['eligible'] for r in relaxed['recommendations'])==2
        assert not c.get('/bank/wealth',headers=auth).json()['data']['orders']


def test_clarifying_clock_keeps_weekday_and_confirmed_date(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        first = chat(c,auth,message='我12月12日要用钱，只有周五有空赎回')
        assert '周五几点' in message(first)
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '机会是 2026-12-04 16:30' in message(ask('下午四点半'))
        assert '重新说明' in message(ask('只有2月30日16:30可以赎回'))
        assert not any(k=='card' for k,_ in ask('确认'))


def test_recover_from_a_single_date_that_is_too_late(tmp_path, original_wealth_catalog):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='12月12日要用钱，只有下周五16:30可以赎回')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        data = result(ask('确认'))['data']
        assert data['no_match'] and data['redeem_days']==['2026-12-11']
        preview = ask('改成本周五有空赎回')
        assert '机会是 2026-12-04 16:30' in message(preview) and not any(k=='card' for k,_ in preview)
        revised = result(ask('确认'))['data']
        assert revised['redeem_days']==['2026-12-04'] and revised['recommendations'][0]['product_code']==CASH['code']

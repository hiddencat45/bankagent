from datetime import date, time

import pytest

from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import assess_deadline, ordinary_cash_window
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm
from test_wealth_request import client, message


START = date(2026, 11, 30)
NEED = date(2026, 12, 12)
CASH = PRODUCT_BY_CODE['5811323020']
SEVEN = PRODUCT_BY_CODE['5811225439']


@pytest.mark.parametrize(('clock','status','latest','cash_by'), [
    (time(14,59), 'matched', '2026-12-08', date(2026,12,11)),
    (time(15), 'review', '2026-12-07', date(2026,12,14)),
    (time(16,30), 'review', '2026-12-07', date(2026,12,14)),
])
def test_unlock_and_strict_cutoff(clock, status, latest, cash_by):
    outcome, reason = assess_deadline(SEVEN, START, NEED, time(16,30), clock)
    assert outcome == status and '须最晚 '+latest in reason
    path = ordinary_cash_window(SEVEN, START, time(16,30), clock).after_cutoff
    assert path.redemption == date(2026,12,8) and path.cash_by == cash_by


def test_holiday_backward_and_forward_agree():
    target = date(2026,10,9)
    status, reason = assess_deadline(CASH,date(2026,9,23),target,time(10),time(16,30))
    assert status == 'matched'
    assert all(s in reason for s in ('须最晚 2026-09-28 16:30','2026-09-29 计为有效申请日',
                                     '2026-09-30 确认','最迟 2026-10-08 到账'))
    assert assess_deadline(CASH,START,date(2026,12,3),time(16,30),time(16,30))[0] == 'excluded'
    assert '最晚申请日待核实' in assess_deadline(CASH,START,date(2027,1,5),time(16,30),time(16,30))[1]


def test_defer_ranking_then_apply_and_explain_the_same_plan(tmp_path, monkeypatch, original_wealth_catalog):
    from bankagent.banking import wealth
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月12日要用钱，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        def preview(text):
            events = ask(text)
            assert not any(t=='card' for t,_ in events)
            return next(d for t,d in events if t=='message')
        preview('我今天下午四点半能买')
        with monkeypatch.context() as guard:
            guard.setattr(wealth,'rank_screened',lambda *a, **kw:pytest.fail('preview ranked products'))
            proposed = preview('我12月12日要用钱，工作日下午四点半才有空赎回')
            assert proposed['date_replies']==['确认改到2026-12-12','保持原日期']
            assert all(x in proposed['text'] for x in ('须最晚 2026-12-08 16:30','2026-12-09 计为有效申请日',
                       '2026-12-10 确认','最迟 2026-12-11 到账','按时到账待核实','确定来不及到账',
                       '首个可提交赎回日为 2026-12-08','无法倒推最晚申请日'))
            assert all(p['short_name'] in proposed['text'] for p in wealth.PRODUCTS)
        data = result(ask('确认'))['data']
        assert data['purchase_at']=='2026-11-30T16:30' and data['redeem_time']=='16:30'
        assert data['request_answers']['budget_minor']==2000000 and data['ranking_priority']=='费用优先'
        assert [r['product_code'] for r in data['recommendations'] if r['eligible']]==[CASH['code']]
        assert '须最晚 2026-12-08 16:30' in message(ask('为什么推荐第一款？'))
        assert '16:30' in preview('最早几号能用上这笔钱')['text']
        preview('保持原日期')
        preview('工作日14:59可以赎回')
        assert '15:00 已到或超过 15:00 赎回截止' in preview('改成15:00')['text']
        preview('14:59')
        earlier = result(ask('确认'))['data']
        assert [r['product_code'] for r in earlier['recommendations'] if r['eligible']]==[SEVEN['code'], CASH['code']]
        assert result(ask('改成流动性优先'))['data']['redeem_time']=='14:59'
        assert not c.get('/bank/wealth',headers=auth).json()['data']['orders']


def test_cold_start_and_ambiguous_clock(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        first = chat(c,auth,message='我12月12日要用钱，工作日四点半才有空赎回')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '几点方便' in message(first)
        assert not any(t=='card' for t,_ in ask('确认'))
        assert '须最晚 2026-12-08 16:30' in message(ask('工作日下午四点半'))
        assert '2026-12-15' in message(ask('选12月15日'))
        assert '多少钱' in message(ask('确认'))
        assert '提前办理赎回' in message(ask('两万元'))


def test_date_after_clock_and_no_match_recovery(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='工作日16:30可以赎回')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '哪一天要用' in message(first)
        assert '用钱日 2026-12-03' in message(ask('12月3日'))
        none = result(ask('确认'))['data']
        assert none['no_match'] and not any(r['eligible'] for r in none['recommendations'])
        assert '须最晚 2026-12-08 16:30' in message(ask('12月12日要用钱，最晚哪天要申请赎回？'))
        ask('保持原日期')
        assert '2026-12-03' in message(ask('最晚几号赎回？'))
        assert '须最晚 2026-12-08 16:30' in message(ask('确认改到12月12日'))
        assert result(ask('确认'))['data']['needs_deadline']=='2026-12-12'


def test_both_clocks_and_spending_constraints_in_one_turn(tmp_path, original_wealth_catalog):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，今天16:30可以申购，12月12日要用钱，工作日14:59可以赎回，费用尽量低，最晚哪天要申请赎回？')
        assert '须最晚 2026-12-08 14:59' in message(first)
        data = result(chat(c,auth,thread_id=first[0][1]['thread_id'],message='确认'))['data']
        assert data['purchase_at']=='2026-11-30T16:30' and data['redeem_time']=='14:59'
        assert data['ranking_priority']=='费用优先' and data['recommendations'][0]['product_code']==SEVEN['code']

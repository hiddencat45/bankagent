from datetime import date, time

import pytest

from bankagent.agent.wealth_purchase_time import redemption_plan
from bankagent.banking.wealth_contracts import assess_deadline, ordinary_cash_window
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm
from test_wealth_redemption_days import CASH, NEED, SEVEN, START
from test_wealth_request import client, message


PLAN = '我12月12日要用钱，周二下午两点半、周五下午四点半有空赎回'
PAIR = [{'day':'周二','time':'14:30'}, {'day':'周五','time':'16:30'}]
BUY = time(16,30)


@pytest.mark.parametrize('separator', ['、','，','和','或'])
def test_each_clock_stays_with_its_day(separator):
    pairs, rest = redemption_plan(PLAN.replace('、', separator))
    assert pairs == [('周二','下午两点半'),('周五','下午四点半')]
    assert rest == '我12月12日要用钱'
    pairs, _ = redemption_plan('本周五14:30、12月8日16:30有空赎回')
    assert pairs == [('本周五','14:30'),('12月8日','16:30')]


def test_latest_verified_across_slots_and_earliest_safe_spend():
    for p, upper in ((CASH,'2026-12-10'),(SEVEN,'2026-12-11')):
        status, why = assess_deadline(p,START,NEED,BUY,redeem_slots=PAIR)
        assert status=='matched'
        assert all(s in why for s in ('比较所有时段，最后一次可核实按时到账的机会是 2026-12-08 14:30',
                   '周二 14:30','周五 16:30','14:30 早于 15:00','16:30 已到或超过 15:00',
                   '最迟 '+upper+' 到账','2026-12-15 才确认'))
    window = ordinary_cash_window(CASH,START,BUY,redeem_slots=PAIR)
    assert (window.after_cutoff.redemption,window.after_cutoff.clock,window.spend_on)==(
        date(2026,12,4),time(16,30),date(2026,12,10))
    swapped = [{'day':'周二','time':'16:30'},{'day':'周五','time':'14:30'}]
    assert assess_deadline(SEVEN,START,NEED,BUY,redeem_slots=swapped)[0]=='review'


def test_same_date_two_clocks_and_holiday():
    slots = [{'day':'2026-12-08','time':'14:59'},{'day':'周二','time':'15:00'}]
    assert '机会是 2026-12-08 14:59。' in assess_deadline(SEVEN,START,NEED,BUY,redeem_slots=slots)[1]
    assert '机会是 2026-12-08 15:00。' in assess_deadline(CASH,START,NEED,BUY,redeem_slots=slots)[1]
    status, why = assess_deadline(CASH,date(2026,9,15),date(2026,10,13),BUY,redeem_slots=PAIR)
    assert status=='matched' and '机会是 2026-10-06 14:30。' in why
    assert '当天休市，按条款顺延，2026-10-08 计为有效申请日' in why


def test_screening_and_explanation_use_confirmed_slots(tmp_path,monkeypatch, original_wealth_catalog):
    from bankagent.banking import wealth
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月12日要用钱，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        ask('我今天16:30能买')
        with monkeypatch.context() as guard:
            guard.setattr(wealth,'rank_screened',lambda *a,**kw:pytest.fail('preview ranked products'))
            proposal = ask(PLAN)
            assert all(s in message(proposal) for s in ('按条款可按时到账 2 款','待核实 2 款','确定来不及到账 6 款'))
            assert not any(kind=='card' for kind,_ in proposal)
        data = result(ask('确认'))['data']
        assert data['redeem_slots']==PAIR and not data.get('redeem_time')
        assert [r['product_code'] for r in data['recommendations'] if r['eligible']]==[SEVEN['code'], CASH['code']]
        assert '机会是 2026-12-08 14:30' in message(ask('为什么推荐第一款？'))
        assert '最早可安排 2026-12-10 用钱' in message(ask('最早几号能用上这笔钱'))
        ask('保持原日期')
        assert result(ask('改成流动性优先'))['data']['redeem_slots']==PAIR
        assert '周五 16:30' in message(ask('周二改成15:00'))
        changed = result(ask('确认'))['data']
        assert {s['day']:s['time'] for s in changed['redeem_slots']}=={'周二':'15:00','周五':'16:30'}
        assert [r['product_code'] for r in changed['recommendations'] if r['eligible']]==[CASH['code']]
        assert '机会是 2026-12-04 16:30' in message(ask('只有周五有空赎回'))
        assert result(ask('确认'))['data']['redeem_slots']==[{'day':'周五','time':'16:30'}]
        assert not c.get('/bank/wealth',headers=auth).json()['data']['orders']


def test_ambiguous_clock_is_clarified_without_losing_other_slot(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        first = chat(c,auth,message='我12月12日要用钱，周二两点半、周五下午四点半有空赎回')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '周二几点' in message(first)
        assert '周二几点' in message(ask('确认改到12月12日'))
        clarified = ask('下午两点半')
        assert all(s in message(clarified) for s in ('周二 14:30','周五 16:30','用钱日 2026-12-12'))
        assert not any(k=='card' for k,_ in clarified)
        assert '多少钱' in message(ask('确认'))


def test_editing_one_day_of_a_shared_clock_and_recovering_from_no_match(tmp_path, original_wealth_catalog):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='今天16:30能买，12月12日要用钱，只有周二和周五16:30可以赎回')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert result(ask('确认'))['data']['redeem_days']==['周二','周五']
        assert '周五 16:30' in message(ask('把周二的赎回时间改为14:30'))
        updated = result(ask('确认'))['data']
        assert sum(r['eligible'] for r in updated['recommendations'])==2
        ask('只有12月11日14:30、12月12日16:30有空赎回')
        assert result(ask('确认'))['data']['no_match']
        recovered = ask(PLAN)
        assert '按条款可按时到账 2 款' in message(recovered) and not any(k=='card' for k,_ in recovered)
        data = result(ask('确认'))['data']
        assert data['redeem_slots']==PAIR and not data.get('no_match')

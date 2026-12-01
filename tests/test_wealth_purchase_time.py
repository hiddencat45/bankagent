from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from bankagent.agent.agent_security import SG_TZ
from bankagent.agent.wealth_purchase_time import planned_timestamp, stated_time
from bankagent.agent.wealth_request import _integer
from bankagent.api.server import create_app
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm
from test_wealth_request import client, message


@pytest.mark.parametrize(('text','expected'),[
    ('我今天下午四点半能买','16:30'),('我今天16：30可以申购','16:30'),
    ('申购时间改成下午四点一刻','16:15'),('今天上午九点零五分能买','09:05'),
    ('今天中午十二点整能买','12:00'),('明天凌晨十二点半能买','00:30'),
    ('我能在今天中午十一点半买','11:30'),('我今天凌晨零点半能买','00:30'),
    ('今天16:30能买，赶不赶得上申购截止，最迟几号到账，最早几号能用？','16:30')])
def test_spoken_subscription_time(text,expected):
    _, clock = stated_time(text,False)
    assert planned_timestamp(date(2026,11,30),clock,_integer).endswith('T'+expected)


def test_time_preview_confirmation_and_preference_use_the_same_receipt(tmp_path,monkeypatch, original_wealth_catalog):
    from bankagent.banking import wealth
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月2号要用，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        def preview(text):
            turn = ask(text)
            assert not any(t=='card' for t,_ in turn)
            return next(d for t,d in turn if t=='message')
        def no_ranking(*args,**kwargs):
            pytest.fail('Time previews must not rank or submit orders')
        with monkeypatch.context() as guard:
            guard.setattr(wealth,'rank_screened',no_ranking)
            estimate = preview('我今天下午四点半能买')
            assert estimate['date_replies']==['选2026-12-05','选2026-12-12','选2026-12-23','保持原日期']
            assert all(s in estimate['text'] for s in ('北京时间','已到或超过 16:00','赶上 17:00','最迟 2026-12-11',
                       '最迟 2026-12-04','最迟 2026-12-22','截止时间待核实','第21页','仍是 2026-12-02'))
            assert all(p['short_name'] in estimate['text'] for p in wealth.PRODUCTS)
            preview('选2026-12-12')
            changed = preview('改成17:00')
            assert '选2026-12-15' in changed['date_replies'] and '确认改到2026-12-12' not in changed['date_replies']
            assert '先选定' in preview('确认')['text']
            preview('今天四点半能买')
            assert preview('确认')['date_replies']==['保持原日期']
            assert '16:30' in preview('下午')['text']
            assert '16:30' in preview('选2026-12-12')['text']
        confirmed = result(ask('确认'))['data']
        assert confirmed['purchase_at']=='2026-11-30T16:30'
        assert confirmed['request_answers']['need_on']=='2026-12-12'
        assert confirmed['request_answers']['budget_minor']==2000000
        assert confirmed['recommendations'][0]['product_code']=='5811225439'
        assert '赶上 17:00' in confirmed['recommendations'][0]['reasons'][-1]
        assert '2026-12-11' in message(ask('为什么推荐第一款？'))
        reranked = result(ask('改成流动性优先'))['data']
        assert reranked['purchase_at']==confirmed['purchase_at']
        assert {r['product_code'] for r in reranked['recommendations'] if r['eligible']}=={'5811323020','5811225439'}
        preview('今天17:01能买')
        preview('保持原日期')
        assert '赶上 17:00' in preview('最早几号能用上这笔钱')['text']
        saved = c.get('/bank/wealth',headers=auth).json()['data']
        assert saved['profile']==result(first)['data']['profile'] and not saved['orders']


def test_start_with_only_a_planned_time_then_collect_actual_budget(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        first = chat(c,auth,message='我今天下午四点半能买')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '仅按产品条款推算' in message(first) and not any(t=='card' for t,_ in first)
        assert '多少钱' in message(ask('确认改到12月12日'))
        assert '提前办理赎回' in message(ask('两万元'))
        assert '备用金' in message(ask('可以'))
        assert c.get('/bank/wealth',headers=auth).json()['data']['profile'] is None


def test_past_planned_day_requires_new_time_and_fresh_confirmation(tmp_path):
    now = [datetime(2026,11,30,12,tzinfo=SG_TZ)]
    api = create_app(demo=True,database_path=tmp_path/'cutoff.db',clock=lambda:now[0])
    with TestClient(api,base_url='http://localhost') as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我今天16:30能买')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        ask('选2026-12-12')
        now[0] = now[0].replace(month=12,day=1)
        assert '原计划申购日已过' in message(ask('确认'))
        assert not any(t=='card' for t,_ in ask('确认'))
        assert '明确计划申购的日期' in message(ask('16:30'))
        revised = ask('今天下午四点半能买')
        assert '2026-12-01 16:30' in message(revised) and not any(t=='card' for t,_ in revised)


def test_uncertain_time_and_transaction_commands_are_not_exact_plans():
    for clock in ('四点半','下午','16:60','24:00','下午四点到五点','16:30左右'):
        with pytest.raises(ValueError):
            planned_timestamp(date(2026,11,30),clock,_integer)
    for text in ('帮我今天16:30买','今天16:30不能买','模拟申购100元','转账给对方','今天16:30要用钱'):
        assert stated_time(text,True) is None

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from bankagent.agent.agent_security import SG_TZ
from bankagent.agent.wealth_request import _parse
from bankagent.api.server import create_app
from test_api_http import chat, login, result
from test_bank_forms import form
from test_query_loop import Scripted, call
from test_wealth import FIELDS, confirm


START = date(2026, 11, 30)
OPENING = '我有两万块，下个月要用，费用尽量低'


def client(tmp_path, model=None):
    return TestClient(create_app(demo=True, database_path=tmp_path/'terms.db', query_model=model,
                                 clock=lambda: datetime(2026, 11, 30, 12, tzinfo=SG_TZ)),
                      base_url='http://localhost')


def message(events):
    return '\n'.join(data['text'] for kind, data in events if kind == 'message')


@pytest.mark.parametrize('model', [None, Scripted()])
def test_understand_then_screen_then_rank_with_versioned_evidence(tmp_path, model, original_wealth_catalog):
    with client(tmp_path,model) as c:
        auth = login(c)
        confirm(c, auth, form(c, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
        original = c.get('/bank/wealth', headers=auth).json()['data']['profile']
        opening = chat(c, auth, message=OPENING)
        assert opening[-1][1]['status']=='NEEDS_CLARIFICATION' and '20,000' in message(opening)
        assert '2026年12月具体哪一天' in message(opening) and '费用优先' in message(opening)
        assert not any(kind=='card' for kind,_ in opening)
        def ask(text):
            return chat(c, auth, thread_id=opening[0][1]['thread_id'], message=text)
        assert ask('12月32日')[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        ranked = ask('15')
        assert '第一款是交银7天41号' in message(ranked) and '0.52%' in message(ranked)
        data = result(ranked)['data']
        assert data['request_answers']['budget_minor']==2000000 and data['needs_deadline']=='2026-12-15'
        assert [r['product_code'] for r in data['recommendations'] if r['recommendation_rank']] == ['5811225439','5811323020']
        rows = {r['product_code']: r for r in data['recommendations']}
        assert not rows['5811223114']['eligible'] and rows['2119987003A']['match_status']=='review'
        why = message(ask('为什么推荐第一款？'))
        assert all(s in why for s in ('0.52%', '0.57%', '2026-12-14','2026-12-15','第21页','第22页'))
        shifted = result(ask('改成流动性优先'))['data']
        assert shifted['needs_deadline']=='2026-12-15' and shifted['recommendations'][0]['product_code']=='5811323020'
        sooner = result(ask('用钱日期改为12月11日'))['data']
        assert [r['product_code'] for r in sooner['recommendations'] if r['eligible']] == ['5811323020']
        stored = c.get('/bank/wealth', headers=auth).json()['data']
        assert stored['profile']==original and stored['orders']==[]


def test_first_time_user_can_finish_without_saving_or_inventing_risk(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        opening = chat(c, auth, message=OPENING)
        def ask(text):
            return chat(c, auth, message=text, thread_id=opening[0][1]['thread_id'])
        assert '提前' in message(ask('十二月十五日'))
        assert '备用金' in message(ask('可以'))
        assert '还款压力' in message(ask('已经扣除并预留'))
        assert '本金亏损' in message(ask('没有借款，也没有还款压力'))
        assert '经验' in message(ask('可以接受小幅亏损'))
        assert '生活或还款' in message(ask('尚不了解，也没买过'))
        data = result(ask('不会影响生活或还款'))['data']
        assert not data['profile_valid'] and data['request_answers']['experience']=='无经验'
        assert data['recommendations'][0]['product_code']=='5811224149'
        assert c.get('/bank/wealth',headers=auth).json()['data']['profile'] is None


def test_spoken_amounts_calendar_and_ambiguity():
    for text in ('我有两万块下个月要用费用尽量低', '预算20,000元，下月要用，费率越低越好'):
        terms, unknown = _parse(text, START, {})
        assert not unknown and terms['budget_minor']==2000000 and terms['need_on'] is None
        assert terms['priority']=='费用优先' and terms['month']=='2026-12-01'
    jan,_ = _parse('下个月要用', date(2026,12,30), {})
    assert _parse('十五号', date(2026,12,31), jan)[0]['need_on']=='2027-01-15'
    with pytest.raises(ValueError):
        _parse('二月三十号', START, {})
    with pytest.raises(ValueError):
        _parse('预算两万三', START, {})
    assert not _parse('费用不重要', START, {})[0].get('priority')


def test_short_deadline_empty_shortlist_and_unverified_windows(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c, auth, form(c, auth,'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
        reply = chat(c, auth, message='预算2万元，12月2号要用，费用尽量低')
        rows = result(reply)['data']['recommendations']
        assert not any(r['eligible'] or r.get('recommendation_rank') for r in rows)
        cash = next(r for r in rows if r['product_code']=='5811323020')
        assert cash['match_status']=='excluded' and '最早' in ''.join(cash['reasons'])
        assert next(r for r in rows if r['product_code']=='2119987003A')['match_status']=='review'
        assert '0 款符合条件' in message(reply)


def test_model_cannot_turn_browsing_or_checking_balance_into_an_interview(tmp_path):
    model = Scripted(call('update_wealth_needs', {'answers':{}}, 'browse'),
                     call('update_wealth_needs', {'answers':{}}, 'start'),
                     call('update_wealth_needs', {'answers':{}}, 'balance'))
    with client(tmp_path, model) as c:
        auth = login(c)
        assert result(chat(c, auth, message='理财产品有哪些'))['operation'] == 'QUERY_WEALTH'
        first = chat(c, auth, message='我想了解理财需求')
        assert first[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        thread = first[0][1]['thread_id']
        balance = chat(c, auth, thread_id=thread, message='不想理财，只想查余额')
        assert result(balance)['operation'] == 'GET_BALANCE'
        assert c.get('/bank/wealth', headers=auth).json()['data']['profile'] is None


def test_existing_model_interview_cannot_turn_a_month_into_a_guessed_date(tmp_path):
    model = Scripted(call('update_wealth_needs',{'answers':{'budget':'20000'}},'a'),
                     call('update_wealth_needs',{'answers':{'need_on':'2026-12-31','horizon_days':'31'}},'b'))
    with client(tmp_path,model) as c:
        auth = login(c)
        initial = chat(c, auth, message='我想拿两万元理财')
        reply = chat(c, auth, thread_id=initial[0][1]['thread_id'], message='这笔钱下个月要用')
        assert '具体哪一天' in message(reply) and '2026-12-31' not in message(reply)
        assert not any(kind=='card' for kind,_ in reply)


def test_unparsed_hard_requirement_cannot_disappear_when_date_is_answered(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c, auth, form(c, auth,'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
        first = chat(c, auth, message=OPENING+'，赎回费必须为零')
        assert '赎回费必须为零' in message(first)
        events = chat(c, auth, thread_id=first[0][1]['thread_id'], message='12月15日')
        assert events[-1][1]['status']=='NEEDS_CLARIFICATION' and not any(kind=='card' for kind,_ in events)


def test_budget_stays_below_available_spare_cash_even_when_fees_are_preferred(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c, auth, form(c, auth,'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
        reply = chat(c, auth, message='我有四万块，12月15日要用，费用尽量低')
        data = result(reply)['data']
        assert data['request_answers']['free_cash_minor'] == 3000000
        assert all(not r['eligible'] and any('闲钱' in reason for reason in r['reasons'])
                   for r in data['recommendations'])


def test_earlier_deadline_then_voluntary_adjustment_in_same_thread(tmp_path, original_wealth_catalog):
    with client(tmp_path, Scripted()) as c:
        auth = login(c)
        confirm(c, auth, form(c, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
        first = chat(c, auth, message='预算2万元，12月15日要用，费用尽量低')
        before = result(first)['data']
        def ask(text):
            return chat(c, auth, thread_id=first[0][1]['thread_id'], message=text)
        empty = ask('把用钱日期提前到12月2号，其他条件不变')
        data = result(empty)['data']
        groups = data['no_match']['groups']
        assert [len(groups[k]) for k in ('late','unverified','other')] == [9,1,0]
        reasons = {p['code']:p['reasons'][0] for p in groups['late']}
        assert '最低持有7天' in reasons['YJ01251202A']
        assert '2026-12-02 才确认赎回' in reasons['5811323020']
        assert groups['unverified'][0]['code']=='2119987003A'
        assert '代销机构' in groups['unverified'][0]['reasons'][0]
        assert all(p['name'] in message(empty) for group in groups.values() for p in group)
        waiting = message(ask('哪些只是到账时间待核实？'))
        assert '华夏现金3号A' in waiting and '交银现金添利' not in waiting
        still_empty = result(ask('日期不变，只改预算为一万元'))['data']
        assert still_empty['needs_deadline']=='2026-12-02' and still_empty['request_answers']['budget_minor']==1000000
        assert still_empty['no_match']['groups']==groups
        assert '0 款符合条件' in message(ask('保持现有条件'))
        assert '具体哪一天' in message(ask('用钱日期改为下个月'))
        assert '0 款符合条件' in message(ask('保持现有条件'))
        assert result(ask('预算改为一万元'))['data']['needs_deadline']=='2026-12-02'
        prompt = ask('愿意调整用钱日期')
        assert prompt[-1][1]['status']=='NEEDS_CLARIFICATION' and not any(t=='card' for t,_ in prompt)
        assert '具体改到哪一天' in message(prompt)
        assert not any(t=='card' for t,_ in ask('12月32号'))
        recovered = result(ask('15号'))['data']
        assert 'no_match' not in recovered and recovered['request_answers']['priority']=='费用优先'
        assert recovered['request_answers']['budget_minor']==1000000
        assert recovered['recommendations'][0]['product_code']=='5811225439'
        assert recovered['request_answers']['loss']==before['request_answers']['loss']
        saved = c.get('/bank/wealth',headers=auth).json()['data']
        assert saved['profile']==before['profile'] and not saved['orders']


def test_form_empty_result_retains_independent_blockers(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        fields = {**FIELDS, 'liquidity':'固定日期', 'need_on':'2026-12-02', 'early_redemption':'可以',
                  'budget':'40000', 'priority':'费用优先'}
        confirm(c, auth, form(c, auth, 'SAVE_WEALTH_PROFILE', **fields))
        empty = form(c, auth, 'RECOMMEND_WEALTH')
        def ask(text):
            return chat(c, auth, thread_id=empty[0][1]['thread_id'], message=text)
        report = result(empty)['data']['no_match']
        assert report['choices']==['调整用钱日期','调整预算','保持现有条件']
        assert not report['groups']['unverified']
        hx, = report['groups']['other']
        assert hx['code']=='2119987003A' and any('闲钱' in reason for reason in hx['reasons'])
        assert all(any('闲钱' in r for r in item['reasons']) for item in report['groups']['late'])
        assert '多少元' in message(ask('日期不能改，我只愿意调整预算'))
        for ambiguous in ('不确定','12月15日'):
            pending = ask(ambiguous)
            assert pending[-1][1]['status']=='NEEDS_CLARIFICATION' and not any(k=='card' for k,_ in pending)
        budget = result(ask('20000'))['data']
        assert budget['needs_deadline']=='2026-12-02' and len(budget['no_match']['groups']['unverified'])==1
        assert 'no_match' not in result(ask('只改日期为12月15日，预算不变'))['data']


def test_budget_only_recovery_keeps_relative_horizon(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c, auth, form(c, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'budget':'40000','priority':'费用优先'}))
        empty = form(c, auth, 'RECOMMEND_WEALTH')
        assert result(empty)['data']['no_match']['choices'] == ['调整预算','保持现有条件']
        revised = chat(c, auth, thread_id=empty[0][1]['thread_id'], message='预算改为2万元')
        data = result(revised)['data']
        assert 'no_match' not in data and data['request_answers']['liquidity']=='可等待'
        assert data['needs_deadline']==result(empty)['data']['needs_deadline']
        assert data['recommendations'][0]['eligible']


@pytest.mark.parametrize('model',[None, Scripted()])
def test_preview_then_confirm_only_selected_date(tmp_path,model,monkeypatch, original_wealth_catalog):
    from bankagent.banking import wealth
    with client(tmp_path,model) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月2号要用，费用尽量低')
        rankings = []
        original = wealth.rank_screened
        def track(rows, answers, *args):
            rankings.append(answers.get('need_on'))
            return original(rows, answers, *args)
        monkeypatch.setattr(wealth, 'rank_screened', track)
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        def preview(text):
            turn = ask(text)
            assert not any(t=='card' for t,_ in turn)
            return next(d for t,d in turn if t=='message')
        opening = preview('那最早几号能用上这笔钱？')
        assert opening['date_replies']==['选2026-12-05','选2026-12-15','选2026-12-24','保持原日期']
        assert all(s in opening['text'] for s in ('仍是 2026-12-02','最迟 2026-12-03','最迟 2026-12-04',
                '交银7天41号','第21页','16:00','华夏现金3号A','北银7天27号A','交易日历','普通赎回'))
        assert '具体用钱日期' in preview('确认')['text']
        assert preview('选2026-12-15')['date_replies']==['确认改到2026-12-15','保持原日期']
        assert '已保留原用钱日期' in preview('保持原日期')['text']
        assert '具体改到哪一天' in preview('调整用钱日期')['text']
        assert '仍是 2026-12-02' in preview('最早几号能用上')['text']
        assert '确认改到2026-12-15' in preview('15')['date_replies']
        assert '核对年月日' in preview('12月32号')['text']
        assert '具体用钱日期' in preview('确认')['text']
        assert '确认改到2026-12-05' in preview('12月5日可以吗？')['date_replies']
        assert not rankings
        data = result(ask('确认'))['data']
        assert '2026-12-05' in rankings
        assert data['request_answers']['need_on']=='2026-12-05'
        assert [r['product_code'] for r in data['recommendations'] if r['eligible']]==['5811323020']
        assert data['request_answers']['budget_minor']==2000000 and data['request_answers']['priority']=='费用优先'
        product = preview('交银7天41号最早几号到账')
        assert product['date_replies']==['选2026-12-15','保持原日期']
        revised = result(ask('按12月15日重新推荐'))['data']
        assert revised['recommendations'][0]['product_code']=='5811225439' and not revised.get('no_match')
        fresh = c.get('/bank/wealth',headers=auth).json()['data']
        assert fresh['profile']==result(first)['data']['profile'] and not fresh['orders']


def test_preview_omits_products_still_blocked_by_budget(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        empty = chat(c,auth,message='预算4万元，12月2日要用，费用尽量低')
        turn = chat(c,auth,thread_id=empty[0][1]['thread_id'],message='最早什么时候能到账')
        msg = next(d for t,d in turn if t=='message')
        assert msg['date_replies']==['保持原日期'] and '闲钱' in msg['text'] and '最迟 2026-12-04' not in msg['text']
        assert not any(t=='card' for t,_ in turn)


def test_confirmation_after_day_changes_requires_refreshed_estimate(tmp_path):
    now = [datetime(2026,11,30,12,tzinfo=SG_TZ)]
    api = create_app(demo=True,database_path=tmp_path/'dated.db',clock=lambda:now[0])
    with TestClient(api,base_url='http://localhost') as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='预算2万元，12月2号要用，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '2026-12-05' in message(ask('最早几号能用上'))
        assert '你选的是' in message(ask('12月5日'))
        now[0] = now[0].replace(day=1,month=12)
        refreshed = ask('确认')
        assert '模拟日期已变化' in message(refreshed) and '最早可安排 2026-12-08' in message(refreshed)
        assert not any(t=='card' for t,_ in refreshed)
        assert result(ask('确认改到2026-12-08'))['data']['request_answers']['need_on']=='2026-12-08'


def test_date_preview_while_comparison_preference_is_open(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        fields = {**FIELDS,'liquidity':'固定日期','need_on':'2026-12-15','early_redemption':'可以'}
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**fields))
        first = form(c,auth,'RECOMMEND_WEALTH')
        assert result(first)['data']['preference_question']
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        assert '最早可安排 2026-12-05' in message(ask('最早几号能用上这笔钱'))
        assert '你选的是 2026-12-05' in message(ask('选2026-12-05'))
        data = result(ask('好的'))['data']
        assert data['request_answers']['priority']=='综合比较'
        assert [r['product_code'] for r in data['recommendations'] if r['eligible']]==['5811323020']

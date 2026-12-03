"""Real HTTP/graph regression for independent, cited funds-plan comparisons."""
from copy import deepcopy

import pytest

from bankagent.banking.wealth_contracts import CONTRACTS
from test_api_http import chat, login, result
from test_bank_forms import form
from test_query_loop import Scripted
from test_wealth import FIELDS, confirm
from test_wealth_request import client, message


def reference(c, frames):
    thread = frames[0][1]['thread_id']
    return deepcopy(c.app.state.service.graph.get_state(
        {'configurable': {'thread_id': thread}}).values['wealth_reference'])


def prepared(c):
    auth = login(c)
    confirm(c, auth, form(c, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption': '可以'}))
    return auth


@pytest.mark.parametrize('question', [
    '交银7天41号，如果我周五下班后赎回，周末能用到这笔钱吗？',
    '5811225439 星期五晚上赎回，周六能取用吗？',
])
def test_specific_share_question_without_profile(tmp_path, question):
    with client(tmp_path, Scripted()) as c:
        auth = login(c)
        turn = chat(c, auth, message=question)
        text = message(turn)
        assert all(w in text for w in ('周末', '确认', '划款', '个人实际到账'))
        evidence = result(turn)['data']
        assert evidence['product_code'] == '5811225439' and evidence['channel'] == '微众银行'
        assert any('第21页' in p['locator'] for p in evidence['passages'].values())
        assert '不能按当周周末' in text and CONTRACTS['5811225439']['source'] == evidence['source']
        assert '问卷' not in text and not any(k == 'interrupt' for k,_ in turn)
        assert c.get('/bank/wealth', headers=auth).json()['data']['profile'] is None


def test_missing_personal_payout_and_wrong_channel_are_not_guessed(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        turn = chat(c, auth, message='2119987003A 周五赎回，周末能用吗？')
        assert '缺少该渠道到个人账户' in message(turn)
        assert '不能按当周周末' not in message(turn)
        wrong = chat(c, auth, message='南京银行的5811225439赎回规则呢？')
        assert '不能套用到其他渠道' in message(wrong)


@pytest.mark.parametrize('opening', [
    '我有5000元，12月20日要交学费，想比较稳一点、到时候能取出的产品',
    '预算五千元，十二月二十号交学费，比较稳一点',
])
def test_purpose_date_amount_and_risk_preference_are_separate(tmp_path, opening):
    with client(tmp_path, Scripted()) as c:
        auth = prepared(c)
        turn = chat(c, auth, message=opening)
        current = reference(c, turn)['plans']['P1']['current']
        terms = current['spending_request']
        assert terms['fund_purpose'] == '学费' and terms['budget_minor'] == 500000
        assert terms['need_on'] == '2026-12-20' and terms['priority'] == '风险优先'
        assert terms['loss'] == '接受波动'  # valid earlier answer, not inferred from “稳”
        assert c.get('/bank/wealth', headers=auth).json()['data']['orders'] == []


@pytest.mark.parametrize('trial_phrase', ['如果改成12月15日要用呢？', '假如用钱日期提前到十二月十五号呢', '先看看改到12月15日'])
def test_trial_adoption_and_previous_receipts(tmp_path, trial_phrase):
    with client(tmp_path, Scripted()) as c:
        auth = prepared(c)
        opening = chat(c, auth, message='我有5000元，12月20日交学费，费用尽量低')
        def ask(text):
            return chat(c, auth, thread_id=opening[0][1]['thread_id'], message=text)
        before = reference(c, opening)['plans']['P1']['current']
        old_timeline = before['rows']['5811225439']['timeline']
        assert old_timeline['deadline'] == '2026-12-20' and old_timeline['paths']
        assert before['rows']['5811225439']['comparison_metrics']['regular_fee_bps'] == 52
        trial = ask(trial_phrase)
        book = reference(c, trial)['plans']['P1']
        assert book['current'] == before and book['trial']['spending_request']['need_on'] == '2026-12-15'
        assert book['trial']['rows']['5811225439']['timeline']['deadline'] == '2026-12-15'
        assert result(trial)['data']['plan_context']['current']['products']
        assert '临时试算' in message(trial) and '未改变' in message(trial)
        assert result(trial)['data']['needs_deadline'] == '2026-12-15'
        assert '2026-12-20' in message(ask('当前方案'))
        adopted = ask('就按15日')
        book = reference(c, adopted)['plans']['P1']
        assert book['current']['spending_request']['need_on'] == '2026-12-15'
        assert book['previous'] == before and 'trial' not in book
        assert '2026-12-20' in message(ask('上一方案'))
        why = message(ask('为什么推荐第一款？'))
        top = next(code for code,row in book['current']['rows'].items() if row['recommendation_rank'] == 1)
        assert CONTRACTS[top]['source'] in why and '条款依据' in why
        assert c.get('/bank/wealth', headers=auth).json()['data']['orders'] == []


@pytest.mark.parametrize('deadline,status,word', [(8, 'excluded', '最早'), (11, 'review', '未能覆盖')])
def test_changed_eligibility_and_ranks_use_real_evidence(tmp_path, original_wealth_catalog, deadline, status, word):
    with client(tmp_path) as c:
        auth = prepared(c)
        opening = chat(c, auth, message='预算5000元，12月20日要用，费用尽量低')
        trial = chat(c, auth, thread_id=opening[0][1]['thread_id'], message=f'如果改成12月{deadline}日要用呢')
        plan = reference(c, trial)['plans']['P1']
        exiting = next(d for d in plan['changes'] if d['product_code'] == '5811225439')
        assert exiting['before']['match_status'] == 'matched' and exiting['after']['match_status'] == status
        assert exiting['after']['source'] == CONTRACTS['5811225439']['source']
        assert exiting['after']['document_hash'] == CONTRACTS['5811225439']['sha256']
        assert ('符合条件 → 不符合条件' if status == 'excluded' else '符合条件 → 待核实') in message(trial)
        assert word in '；'.join(exiting['after']['reasons'])


def test_two_plans_are_isolated_and_stop_allows_other_query(tmp_path):
    with client(tmp_path) as c:
        auth = prepared(c)
        opening = chat(c, auth, message='预算5000元，12月20日交学费，费用尽量低')
        def ask(text):
            return chat(c, auth, thread_id=opening[0][1]['thread_id'], message=text)
        first = reference(c, opening)['plans']['P1']['current']
        second = ask('另外一笔计划：我有8000元，12月25日交房租，费用尽量低')
        before = reference(c, second)['plans']['P2']['current']
        assert reference(c, second)['plans']['P1']['current'] == first
        switched = ask('切换到P1')
        assert 'P1' in message(switched)
        assert result(switched)['data']['plan_context']['plan_id'] == 'P1'
        ask('如果改为12月15日')
        adopted = ask('采用试算方案')
        assert reference(c, adopted)['plans']['P2']['current'] == before
        assert reference(c, adopted)['plans']['P1']['previous'] == first
        ask('停止理财推荐')
        assert result(ask('查询余额'))['operation'] == 'GET_BALANCE'
        assert 'P1' in message(ask('切换到P1'))
        assert reference(c, ask('当前方案'))['plans']['P2']['current'] == before


def test_invalid_trial_and_cancel_leave_current_intact(tmp_path):
    with client(tmp_path) as c:
        auth = prepared(c)
        opening = chat(c, auth, message='预算5000元，12月20日要用，费用尽量低')
        def ask(text):
            return chat(c, auth, thread_id=opening[0][1]['thread_id'], message=text)
        original = reference(c, opening)['plans']['P1']['current']
        invalid = ask('如果改成12月32日呢')
        assert reference(c, invalid)['plans']['P1']['current'] == original
        trial = ask('12月15日')
        assert reference(c, trial)['plans']['P1']['current'] == original
        wrong = ask('就按16日')
        assert '请明确采用' in message(wrong)
        cancelled = ask('取消试算')
        plan = reference(c, cancelled)['plans']['P1']
        assert plan['current'] == original and 'trial' not in plan


def test_adoption_rereads_business_date_instead_of_replaying_trial(tmp_path):
    from datetime import datetime
    from fastapi.testclient import TestClient
    from bankagent.agent.agent_security import SG_TZ
    from bankagent.api.server import create_app
    clock = [datetime(2026, 11, 30, 12, tzinfo=SG_TZ)]
    with TestClient(create_app(demo=True, database_path=tmp_path/'clock.db', clock=lambda: clock[0]),
                    base_url='http://localhost') as c:
        auth = prepared(c)
        opening = chat(c, auth, message='预算5000元，12月20日要用，费用尽量低')
        def ask(text):
            return chat(c, auth, thread_id=opening[0][1]['thread_id'], message=text)
        trial = reference(c, ask('如果改到12月15日'))['plans']['P1']['trial']
        clock[0] = datetime(2026, 12, 14, 12, tzinfo=SG_TZ)
        adopted = reference(c, ask('采用试算方案'))['plans']['P1']['current']
        assert trial['day'] == '2026-11-30' and adopted['day'] == '2026-12-14'
        assert any(r['match_status'] == 'matched' for r in trial['rows'].values())
        assert not any(r['match_status'] == 'matched' for r in adopted['rows'].values())


def test_stable_preference_does_not_invent_first_time_loss_acceptance(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        opening = chat(c, auth, message='我有5000元，12月20日交学费，想比较稳一点')
        def ask(text):
            return chat(c, auth, thread_id=opening[0][1]['thread_id'], message=text)
        ask('可以提前赎回')
        ask('已经扣除并预留')
        question = ask('没有借款，也没有还款压力')
        assert '本金亏损' in message(question)
        assert 'loss' not in reference(c, question)['spending_request']
        stopped = ask('本金不能少')
        assert '不保本' in message(stopped) and not any(k == 'card' for k,_ in stopped)

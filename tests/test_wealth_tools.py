"""Main-Agent tool observations, amount confirmation and independent plans."""
from copy import deepcopy
import json

from test_api_http import chat, login, result
from test_query_loop import Scripted, call, answer
from test_wealth_plans import reference, prepared
from test_wealth_request import client, message


ANSWERS = {'budget': '5000', 'need_on': '2026-12-20', 'fund_purpose': '学费',
           'reserve': '已预留', 'debt': '无压力', 'liquidity': '固定日期',
           'early_redemption': '可以', 'loss': '接受小幅亏损',
           'experience': '有经验', 'impact': '不会', 'priority': '费用优先'}


def test_tool_plan_confirms_amount_then_compares_and_trials_without_bank_write(tmp_path):
    model = Scripted(call('wealth_plan', {'answers': ANSWERS}),
                     call('wealth_plan', {}), answer('模型不能替换金额或日期'),
                     call('wealth_plan', {'action': 'trial', 'deadline_shift_days': -5}), answer())
    with client(tmp_path, model) as c:
        auth = login(c)
        opening = chat(c, auth, message='请围绕这笔学费安排，给出可以比较的选择。')
        assert '确认金额' in message(opening) and '尚未筛选产品' in message(opening)
        assert not reference(c, opening).get('plans')
        thread = opening[0][1]['thread_id']
        confirmed = chat(c, auth, thread_id=thread, message='确认金额')
        data = result(confirmed)['data']
        assert data['request_answers']['budget_minor'] == 500000
        assert data['plan_context']['current']['conditions']['fund_purpose'] == '学费'
        assert any(row['timeline']['paths'] for row in data['recommendations'])
        observed = json.loads(next(m['content'] for m in reversed(model.requests[-1]) if m['role'] == 'tool'))
        assert all('timeline' not in row and 'comparison_metrics' not in row for row in observed['data']['recommendations'])
        assert observed['data']['recommendations'][0]['reasons'] == data['recommendations'][0]['reasons']
        before = deepcopy(reference(c, confirmed)['plans']['P1']['current'])
        trial = chat(c, auth, thread_id=thread, message='学费如果提前五天交，这两套安排有什么差异？')
        book = reference(c, trial)['plans']['P1']
        assert book['current'] == before
        assert book['trial']['spending_request']['need_on'] == '2026-12-15'
        assert result(trial)['data']['plan_context']['mode'] == 'trial'
        adopted = chat(c, auth, thread_id=thread, message='就按15日')
        book = reference(c, adopted)['plans']['P1']
        assert book['previous'] == before and 'trial' not in book
        assert book['current']['spending_request']['need_on'] == '2026-12-15'
        stored = c.get('/bank/wealth', headers=auth).json()['data']
        assert stored['profile'] is None and stored['orders'] == []


def test_product_tool_uses_exact_channel_and_cited_passages_without_questionnaire(tmp_path):
    model = Scripted(call('wealth_product_terms', {'product_code': '5811225439', 'channel': '微众银行',
                                                  'question': '周五下班后赎回，周末能用吗？'}),
                     answer('保证周六到账，收益最高'))
    with client(tmp_path, model) as c:
        auth = login(c)
        turn = chat(c, auth, message='请解释我刚指定的这份资料。')
        data = result(turn)['data']
        assert data['channel'] == '微众银行' and data['product_code'] == '5811225439'
        assert data['passages']['cash']['locator'] and data['source'].startswith('https://')
        assert '不能按当周周末' in message(turn) and '保证周六到账' not in message(turn)
        assert c.get('/bank/wealth', headers=auth).json()['data']['profile'] is None


def test_wrong_channel_and_invalid_model_fields_do_not_mutate_plans(tmp_path):
    model = Scripted(call('wealth_product_terms', {'product_code': '5811225439', 'channel': '南京银行', 'question': '到账'}),
                     call('wealth_plan', {'answers': {'budget': '999999999999', 'risk_level': 'R1'}}))
    with client(tmp_path, model) as c:
        auth = login(c)
        rejected = chat(c, auth, message='核对我提供的渠道资料。')
        assert '不能套用' in message(rejected)
        rejected = chat(c, auth, message='处理我的另一笔资金安排。')
        assert not reference(c, rejected).get('plans')
        assert c.get('/bank/wealth', headers=auth).json()['data']['orders'] == []


def test_cashflow_is_only_reference_and_deletion_requires_amount_reconfirmation(tmp_path):
    from test_personal_statements import upload, commit
    model = Scripted(call('wealth_plan', {'use_statement_reference': True}),
                     call('wealth_plan', {'answers': ANSWERS}),
                     call('wealth_plan', {}),
                     call('wealth_plan', {}), answer())
    with client(tmp_path, model) as c:
        auth = login(c)
        batch = commit(c, auth, upload(c, auth))
        opening = chat(c, auth, message='想让这些生活收支帮我准备一笔资金安排。')
        cash = result(opening)['data']['statement_reference']
        assert cash['cash_change_minor'] == -74375 and cash['dataset_version'] == 1
        assert '净流入不等于可投资金额' in message(opening)
        assert not reference(c, opening)['tool_draft']['terms'].get('budget_minor')
        thread = opening[0][1]['thread_id']
        proposed = chat(c, auth, thread_id=thread, message='用我另行预留的五千元比较，具体安排如前面所说。')
        assert result(proposed)['data']['proposed_amount_minor'] == 500000
        c.delete('/bank/statements/batches/'+batch['batch_id'], headers=auth)
        changed = chat(c, auth, thread_id=thread, message='确认金额')
        assert '账单依据已变化' in message(changed)
        assert not reference(c, changed).get('plans')
        assert result(changed)['data']['statement_reference']['count'] == 0
        compared = chat(c, auth, thread_id=thread, message='确认金额')
        snapshot = reference(c, compared)['plans']['P1']['current']
        assert snapshot['spending_request']['budget_minor'] == 500000
        assert snapshot['statement_reference']['dataset_version'] == 2
        assert snapshot['statement_reference']['count'] == 0
        chat(c, auth, thread_id=thread, message='如果改成12月15日要用呢')
        commit(c, auth, upload(c, auth))
        adopted = chat(c, auth, thread_id=thread, message='就按15日')
        assert '比较金额 5,000 元保持不变' in message(adopted)
        book = reference(c, adopted)['plans']['P1']
        assert book['current']['spending_request']['need_on'] == '2026-12-15'
        assert book['previous'] == snapshot
        assert book['current']['statement_reference']['dataset_version'] == 3
        assert c.get('/bank/wealth', headers=auth).json()['data']['orders'] == []


def test_model_adopt_call_cannot_replace_user_confirmation(tmp_path):
    model = Scripted(call('wealth_plan', {'action': 'adopt'}))
    with client(tmp_path, model) as c:
        auth = prepared(c)
        opening = chat(c, auth, message='预算5000元，12月20日交学费，费用尽量低')
        thread = opening[0][1]['thread_id']
        before = reference(c, opening)['plans']['P1']['current']
        chat(c, auth, thread_id=thread, message='如果改成12月15日要用呢')
        undecided = chat(c, auth, thread_id=thread, message='我还没决定是否采用。')
        assert reference(c, undecided)['plans']['P1']['current'] == before
        assert '当前方案未改变' in message(undecided)


def test_personal_dates_do_not_use_the_simulated_bank_calendar(tmp_path):
    from datetime import datetime
    from fastapi.testclient import TestClient
    from bankagent.agent.agent_security import SG_TZ
    from bankagent.api.server import create_app
    from test_personal_statements import upload, commit, query
    bank_clock = lambda: datetime(2026, 10, 18, 12, tzinfo=SG_TZ)
    actual_clock = lambda: datetime(2026, 12, 2, 12, tzinfo=SG_TZ)
    with TestClient(create_app(demo=True, database_path=tmp_path/'clocks.db', clock=bank_clock,
                              analysis_clock=actual_clock), base_url='http://localhost') as c:
        auth = prepared(c)
        commit(c, auth, upload(c, auth))
        month = query(c, auth, period='本月')
        assert month['start'] == '2026-12-01' and month['count'] == 0
        compared = chat(c, auth, message='预算5000元，12月20日交学费，费用尽量低')
        data = result(compared)['data']
        assert data['day'] == '2026-12-02'
        assert data['plan_context']['current']['computed_on'] == '2026-12-02'
        assert data['request_answers']['horizon_days'] == 18
        assert c.get('/bank/wealth', headers=auth).json()['data']['day'] == '2026-10-18'


def test_inconsistent_model_relative_date_cannot_change_the_plan(tmp_path):
    model = Scripted(call('wealth_plan', {'action': 'trial', 'answers': {'need_on': '2026-12-16'}}))
    with client(tmp_path, model) as c:
        auth = prepared(c)
        opening = chat(c, auth, message='预算5000元，12月20日交学费，费用尽量低')
        previous = reference(c, opening)['plans']['P1']['current']
        invalid = chat(c, auth, thread_id=opening[0][1]['thread_id'], message='学费如果提前五天交，重新估一下。')
        assert '相对天数与候选日期不一致' in message(invalid)
        plan = reference(c, invalid)['plans']['P1']
        assert plan['current'] == previous and 'trial' not in plan

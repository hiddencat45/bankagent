"""Product summaries are grounded, topic-specific and independent of a questionnaire."""
import json

import pytest

from bankagent.agent.wealth_answer import finish, terms_outcome
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import CONTRACTS
from test_api_http import chat, login, result
from test_query_loop import Scripted, call, answer
from test_wealth_request import client, message


CODE = '5811323020'


def point(text, refs=('C1',)):
    return {'text': text, 'refs': list(refs)}


def test_direct_overview_and_followup_use_ai_without_profile_or_orders(tmp_path):
    points = [point('这款现金管理产品的风险与取用规则值得一起看。'),
              point('管理人评级R1，产品非保本。'),
              point('三项常规年费率合计0.57%。', ('C2',)),
              point('未设置逐笔最低持有天数。', ('C3',))]
    model = Scripted(call('answer_with_evidence', {'points': points}),
                     call('answer_with_evidence', {'points': [point('三项常规年费率合计0.57%。')]}))
    with client(tmp_path, model) as c:
        auth = login(c)
        first = chat(c, auth, message=f'介绍一下微众银行的{CODE}')
        assert '风险与取用规则值得一起看' in message(first)
        assert '资料摘要' not in message(first) and 'http' not in message(first)
        data = result(first)['data']
        assert set(data['passages']) == {'risk','fees','holding','application','cash'}
        assert data['source'] == CONTRACTS[CODE]['source']
        follow = chat(c, auth, thread_id=first[0][1]['thread_id'], message='那费用呢？')
        assert list(result(follow)['data']['passages']) == ['fees']
        assert '0.57%' in message(follow) and '赎回截止' not in message(follow)
        observed = json.loads(model.requests[-1][1]['content'])
        assert set(observed['evidence']) == {'C1'}
        state = c.get('/bank/wealth', headers=auth).json()['data']
        assert state['profile'] is None and state['orders'] == []


def test_model_selected_product_tool_uses_same_summary_and_receipt(tmp_path):
    model = Scripted(call('wealth_product_terms', {'product_code': CODE, 'channel':'微众银行','question':'费用'}),
                     answer('保证获利'),
                     call('answer_with_evidence', {'points':[point('三项常规年费率合计0.57%。')]}))
    with client(tmp_path, model) as c:
        turn = chat(c, login(c), message='请解读我指定的那份资料。')
        assert '保证获利' not in message(turn) and '0.57%' in message(turn)
        assert result(turn)['data']['explanation'] == message(turn)


@pytest.mark.parametrize('bad', [
    RuntimeError('unavailable'),
    call('answer_with_evidence', {'points':[point('费率只有0.001%。')]}),
    call('answer_with_evidence', {'points':[point('费率为0.57%。', ('C99',))]}),
    call('answer_with_evidence', {'points':[point('产品保证收益。')]}),
])
def test_failed_summary_preserves_facts_and_source(bad):
    raw = terms_outcome(PRODUCT_BY_CODE[CODE], '费用', {'product_focus':CODE})
    output = finish(raw, '费用', Scripted(bad))
    assert '资料摘要' in output['response'] and '0.57%' in output['response']
    assert '0.001%' not in output['response'] and '保证收益' not in output['response']
    assert output['result']['data']['passages'] == raw['result']['data']['passages']


def test_missing_personal_payout_notice_remains_visible_with_model_summary():
    product = PRODUCT_BY_CODE['2119987003A']
    raw = terms_outcome(product, '周五赎回，周末能用吗', {'product_focus':product['code']})
    output = finish(raw, '周五赎回，周末能用吗', Scripted(
        call('answer_with_evidence', {'points':[point('请核对普通赎回的受理规则。')]})))
    assert '缺少该渠道到个人账户' in output['response']
    assert '管理人划款不等于个人实际到账' in output['response']


def test_timing_conclusion_is_separate_from_citable_contracts():
    model = Scripted(call('answer_with_evidence', {'points':[point('普通赎回需要先确认份额。')]}))
    raw = terms_outcome(PRODUCT_BY_CODE[CODE], '周五下班后赎回，周末能用吗', {})
    output = finish(raw,'周五下班后赎回，周末能用吗',model)
    assert output['response'].count('不能按当周周末') == 1
    assert '不重复这些结论' in model.requests[0][0]['content']
    facts = json.loads(model.requests[0][1]['content'])['evidence']
    assert set(facts) == {'C1','C2'}  # Every citation has a visible passage in the receipt.


def test_model_cannot_infer_user_clock_from_leaving_work():
    raw = terms_outcome(PRODUCT_BY_CODE[CODE], '周五下班后赎回，周末能用吗', {})
    model = Scripted(call('answer_with_evidence',{'points':[
        point('周五下班后提交赎回已超过15:00截止时间。')]}))
    output = finish(raw,'周五下班后赎回，周末能用吗',model)
    assert '已超过15:00' not in output['response'] and '资料摘要' in output['response']


def test_summary_cancel_is_not_presented_as_success():
    from bankagent.agent.progress import QueryCancelled
    raw = terms_outcome(PRODUCT_BY_CODE[CODE], '费用', {})
    with pytest.raises(QueryCancelled):
        finish(raw,'费用',Scripted(QueryCancelled()))


def test_product_focus_does_not_capture_a_new_statement_question(tmp_path):
    model = Scripted(call('answer_with_evidence',{'points':[point('三项常规年费率合计0.57%。')]}),
                     call('statement_overview',{}),answer())
    with client(tmp_path,model) as c:
        auth = login(c)
        first = chat(c,auth,message=f'{CODE} 费用是多少？')
        following = chat(c,auth,thread_id=first[0][1]['thread_id'],message='帮我了解一下这份账单的情况')
        assert result(following)['operation'] == 'STATEMENT_OVERVIEW'

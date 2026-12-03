"""Financial prose must retain the field, category, sign and query scope."""
from datetime import date
from types import SimpleNamespace

import pytest

from bankagent.agent.statement_reply import grounded_reply, StatementStream, observation
from bankagent.banking.statement_analysis import analyze, Filters
from bankagent.banking.statement_files import parse_file
from test_personal_statements import CSV, client, upload, commit
from test_api_http import login, chat
from test_query_loop import Scripted, call, answer


@pytest.fixture
def results():
    data = analyze(1, parse_file('wechat.csv', CSV)['rows'], Filters(), date(2026, 10, 8))
    return [{'operation':'STATEMENT_QUERY', 'status':'COMPLETED', 'data':data}]


@pytest.mark.parametrize('wrong', [
    '住宿消费35.50元，餐饮消费500元。',
    '这份账单实际一共花了600元。',
    '住宿净消费543.75元。',
    '住宿消费，净消费543.75元。',
    '净流入743.75元。',
    '总流出100元。',
    '住宿消费六百元。',
    '住宿消费5,00元。',
    '当前已导入5条记录。',  # A query count is not the size of the whole dataset.
])
def test_misbound_amounts_never_reach_final_or_stream(results, monkeypatch, wrong):
    emitted = []
    monkeypatch.setattr('bankagent.agent.progress.validated_segment', emitted.append)
    stream = StatementStream(results)
    stream.feed({'content':wrong}, SimpleNamespace(calls={}))
    assert emitted == []
    assert wrong not in grounded_reply(wrong, results)
    stream.feed({'content':'净消费543.75元。'}, SimpleNamespace(calls={}))
    assert emitted == ['净消费543.75元。']


def test_valid_clauses_keep_categories_dates_negative_cash_and_stream(results):
    text = '10-01至10-04，净消费543.75元。住宿消费500元，餐饮消费35.50元。净流入-743.75元。'
    assert grounded_reply(text, results) == text
    facts = observation(results[0])['display_facts']
    assert '住宿净消费500.00元' in facts
    assert '净流入-743.75元' in facts


def test_prior_query_amounts_are_not_current_evidence(results):
    current = {'operation':'STATEMENT_QUERY', 'status':'COMPLETED', 'data':{
        **results[0]['data'], 'net_expense_minor':3550,
        'by_category':[{'category':'餐饮', 'amount_minor':3550}]}}
    wrong = '净消费543.75元。'
    assert wrong not in grounded_reply(wrong, results + [current])
    assert grounded_reply('净消费35.50元。', results + [current]) == '净消费35.50元。'


def test_currency_formatting_and_negative_category_are_supported(results):
    results[0]['data']['net_expense_minor'] = 154375
    results[0]['data']['by_category'] = [{'category':'住宿', 'amount_minor':-10000}]
    text = '净消费 1,543.75 元。住宿净消费-100元。'
    assert grounded_reply(text, results) == text


@pytest.mark.parametrize('wrong', ['住宿消费35.50元，餐饮消费500元。', '这份账单实际一共花了600元。'])
def test_http_reply_does_not_publish_misbound_amounts(tmp_path, wrong):
    model = Scripted(call('statement_query', {'period':'全部'}), answer(wrong))
    with client(tmp_path, model) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth))
        frames = chat(api, auth, message='这份账单主要花在哪里了？')
        assert wrong not in str(frames)
        assert '543.75' in str(frames)
        assert '住宿 500.00 元' in str(frames)

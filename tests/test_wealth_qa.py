import hashlib
import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bankagent.api.server import create_app
from bankagent.banking.wealth import PRODUCTS, PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import CONTRACTS, TOPICS, assess_deadline, lookup_terms
from test_api_http import chat, login
from test_bank_forms import form
from test_query_loop import CLOCK, Scripted, call
from test_wealth import FIELDS, confirm


def test_every_catalog_share_has_an_exact_source_and_six_citable_topics():
    evidence = Path(__file__).resolve().parents[1] / 'docs/evidence/wealth-contracts-20261130'
    assert set(CONTRACTS) == set(PRODUCT_BY_CODE) == {p.stem for p in evidence.glob('*') if p.is_file()}
    for product in PRODUCTS:
        code = product['code']
        document = CONTRACTS[code]
        snapshot, = evidence.glob(code + '.*')
        assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == document['sha256']
        assert document['source'] == product['source']
        assert set(document['passages']) == set(TOPICS)
        for topic, keywords in TOPICS.items():
            answer = lookup_terms(product, keywords[0])
            assert code in answer and document['passages'][topic]['locator'] in answer
    hx = lookup_terms(PRODUCT_BY_CODE['2119987003A'], '赎回多久到账')
    assert '代销机构规定' in hx and 'A份额' in hx


def test_fourteen_day_contract_uses_two_days_for_both_confirmations():
    # Mon Nov 30 before/after cutoff -> Dec 2/3 confirmed -> Dec 16/17 redeem
    # -> Dec 18/21 confirmed -> Dec 22/23 end of normal payment window.
    product = PRODUCT_BY_CODE['5811225192']
    status, reason = assess_deadline(product, date(2026,11,30), date(2026,12,23))
    assert status == 'review' and '2026-12-22 或 2026-12-23' in reason
    assert assess_deadline(product, date(2026,11,30), date(2026,12,24))[0] == 'matched'


def recommend(client, auth):
    pending = form(client, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'priority':'风险优先', 'horizon_days':'400'})
    confirm(client, auth, pending)
    return form(client, auth, 'RECOMMEND_WEALTH')


def reply(frames):
    return '\n'.join(payload['text'] for event, payload in frames if event == 'message')


@pytest.mark.parametrize('model_mode', [True, False])
def test_chat_resolves_which_pick_and_grounded_followups(model_mode, tmp_path):
    generated = {'points':[{'text':'这款产品按三项常规年费率合计比较。', 'refs':['C1']}]}
    # Returning an ungrounded number on the second call must fall back to the contract.
    bad = {'points':[{'text':'常规费率只有0.001%。', 'refs':['C1']}]}
    model = Scripted(call('answer_with_evidence', generated), call('answer_with_evidence', bad)) if model_mode else None
    with TestClient(create_app(demo=True, database_path=tmp_path/'qa.sqlite3', query_model=model, clock=CLOCK),
                    base_url='http://localhost') as c:
        auth = login(c)
        frames = recommend(c, auth)
        thread = frames[0][1]['thread_id']
        def ask(question):
            return chat(c, auth, thread_id=thread, message=question)
        clarify = ask('为什么推荐这款？')
        assert clarify[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        assert '华夏现金3号A' in reply(clarify) and '交银现金添利1号B' in reply(clarify)
        picked = reply(ask('第二款，费用呢？'))
        assert '5811323020' in picked and '优先推荐第2款' in picked and '第24页' in picked and '0.57%' in picked
        if model_mode:
            assert '这款产品按三项常规年费率合计比较。 [C1]' in picked
            facts = json.loads(model.requests[0][1]['content'])
            assert facts['product'] == '交银现金添利1号B' and '0.57%' in facts['evidence']['C1']
            assert any('预算覆盖起投金额' in value for value in facts['evidence'].values())
            assert 'account_id' not in str(facts) and 'orders' not in str(facts)
        later = reply(ask('那到账呢？'))
        assert '5811323020' in later and '第23页' in later and '0.001%' not in later
        assert '没有这个份额' in reply(ask('为什么推荐9999999999？'))
        assert not c.get('/bank/wealth', headers=auth).json()['data']['orders']

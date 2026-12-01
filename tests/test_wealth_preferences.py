from datetime import date

import pytest
from fastapi.testclient import TestClient

from bankagent.agent.wealth_qa import preference_reply
from bankagent.api.server import create_app
from bankagent.banking.wealth import comparison
from bankagent.banking.wealth_ranking import preference_difference, shortlist
from test_api_http import chat, login, result
from test_bank_forms import form
from test_query_loop import CLOCK, Scripted, call
from test_wealth import ANSWERS, FIELDS, confirm


@pytest.mark.parametrize('answer, leader', [('我更看重费用', '5811223114'), ('取用灵活', '5811323020'),
                                           ('都可以', '5811323020')])
def test_preference_question_then_cited_ranking(tmp_path, answer, leader):
    with TestClient(create_app(demo=True, database_path=tmp_path/'ranking.db', clock=CLOCK),
                    base_url='http://localhost') as client:
        auth = login(client)
        confirm(client, auth, form(client, auth, 'SAVE_WEALTH_PROFILE', **FIELDS))
        first = form(client, auth, 'RECOMMEND_WEALTH')
        thread = first[0][1]['thread_id']
        pool = result(first)['data']
        assert first[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        assert not any(row['recommendation_rank'] for row in pool['recommendations'])
        assert pool['preference_question']['费用优先'] == '5811223114'
        assert pool['preference_question']['流动性优先'] == '5811323020'
        def ask(message):
            return chat(client, auth, thread_id=thread, message=message)
        assert ask('费用和流动性有什么区别？')[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        ranked = result(ask(answer))['data']
        top = ranked['recommendations'][0]
        assert top['recommendation_rank'] == 1 and top['product_code'] == leader
        assert {r['product_code'] for r in pool['recommendations'] if r['eligible']} == {
            r['product_code'] for r in ranked['recommendations'] if r['eligible']}
        assert {d['code'] for d in top['ranking_sources']} == {'5811223114', '5811323020'}
        assert all(d['source'].startswith('https://') and d['terms'] for d in top['ranking_sources'])
        why = ask('为什么推荐第一款？')
        reply = next(d['text'] for e,d in why if e=='message')
        assert leader in reply and '条款依据' in reply
        assert '对照条款' in reply and '对照原文' in reply and '[P1]' in reply
        assert ranked['profile']['answers']['priority'] == '综合比较' and ranked['orders'] == []
        immediate = result(chat(client, auth, message='给我推荐理财，我更看重费用'))['data']
        assert immediate['recommendations'][0]['product_code']=='5811223114'
        switched = result(ask('改成流动性优先'))['data']
        assert switched['recommendations'][0]['product_code'] == '5811323020'


@pytest.mark.parametrize('tool', ['recommend_wealth', 'query_wealth'])
def test_model_receives_no_occasion_to_invent_rank_and_changed_profile_is_rescreened(tmp_path, tool):
    model = Scripted(call(tool, {}, 'read'))
    with TestClient(create_app(demo=True, database_path=tmp_path/'stale.db', clock=CLOCK, query_model=model),
                    base_url='http://localhost') as client:
        auth = login(client)
        confirm(client, auth, form(client, auth, 'SAVE_WEALTH_PROFILE', **FIELDS))
        first = chat(client, auth, message='推荐理财')
        assert first[-1][1]['status'] == 'NEEDS_CLARIFICATION' and len(model.requests) == 1
        thread = first[0][1]['thread_id']
        confirm(client, auth, form(client, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'loss':'不能亏损'}))
        revised = result(chat(client, auth, thread_id=thread, message='费用优先'))['data']
        assert not any(r['eligible'] or r['recommendation_rank'] for r in revised['recommendations'])
        assert len(model.requests) == 1 and revised['orders'] == []


def test_only_ask_for_a_visible_difference():
    products = [dict(code=str(i), short_name=str(i), hold_days=hold, issuer_risk=1, regular_fee_bps=fee)
                for i,(hold,fee) in enumerate([(0,10),(3,30),(7,20)])]
    rows = [dict(product_code=p['code'], eligible=True) for p in products]
    difference = preference_difference(products, rows)
    assert difference['position'] == 2
    screened = [dict(r, match_status='matched', remaining_days=90) for r in rows]
    neutral = shortlist(products, screened, '综合比较', difference=difference)
    assert [r['product_code'] for r in neutral if r['recommendation_rank']] == ['0']
    assert neutral[0]['recommendation_label'] == '两种排序共同的首选'
    rows[-1]['eligible'] = False
    assert preference_difference(products, rows) is None
    products[1]['regular_fee_bps'] = 10
    assert preference_difference(products, rows) is None
    day = date(2026,11,30)
    for args in ({**ANSWERS,'loss':'不能亏损'}, {**ANSWERS,'priority':'流动性优先'},
                 {**ANSWERS,'priority':'费用优先'}, {**ANSWERS,'priority':'风险优先'}):
        assert 'preference_question' not in comparison(args,day)
    for ambiguous in ('费用和流动性', '我不看重费用', '流动性优先吗？', '费用优先，帮我买入'):
        assert preference_reply(ambiguous) is None

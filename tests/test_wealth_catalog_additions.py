from datetime import date, time
from decimal import Decimal
import re

from bankagent.banking.wealth import PRODUCTS, PRODUCT_BY_CODE, comparison
from bankagent.banking.wealth_contracts import CATALOG_ADDITIONS, assess_deadline, lookup_terms
from test_wealth import ANSWERS, FIELDS, confirm
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth_request import client, message


def test_new_share_enters_regular_screening_and_uses_its_own_contract():
    product = PRODUCT_BY_CODE['5811226018']
    day = date(2026, 11, 30)
    before = assess_deadline(product, day, date(2026,12,23), time(15,59), time(15,59))
    after = assess_deadline(product, day, date(2026,12,23), time(16), time(16))
    assert before[0] == 'matched' and '2026-12-22' in before[1]
    assert after[0] != 'matched'
    rows = comparison({**ANSWERS, 'horizon_days':400}, day)['recommendations']
    assert {r['product_code'] for r in rows if r['eligible']} >= {'5811226018','5811225514'}
    assert len(rows) == len(PRODUCTS) == len(PRODUCT_BY_CODE)
    for code, record in CATALOG_ADDITIONS.items():
        answer = lookup_terms(PRODUCT_BY_CODE[code], '赎回确认和到账')
        assert code in answer and record['contract']['channel'] in answer
        assert record['contract']['passages']['cash']['locator'] in answer
        rates = re.findall(r'(\d+(?:\.\d+)?)%', record['contract']['passages']['fees']['text'])
        sales, management, custody, total = map(Decimal, rates)
        assert sales + management + custody == total
        assert total * 100 == record['product']['regular_fee_bps']


def test_expanded_catalog_updates_actual_recommendation_and_cites_the_new_winner(tmp_path):
    from test_wealth_redemption_slots import PLAN
    with client(tmp_path) as c:
        auth = login(c)
        confirm(c,auth,form(c,auth,'SAVE_WEALTH_PROFILE',**{**FIELDS,'early_redemption':'可以'}))
        first = chat(c,auth,message='我有两万块，12月12日要用钱，费用尽量低')
        def ask(text):
            return chat(c,auth,thread_id=first[0][1]['thread_id'],message=text)
        ask('我今天16:30能买')
        ask(PLAN)
        ranked = result(ask('确认'))['data']['recommendations']
        assert {r['product_code'] for r in ranked} == set(PRODUCT_BY_CODE)
        leader = next(r for r in ranked if r['recommendation_rank']==1)
        assert leader['eligible'] and leader['product_code']=='5811226841'
        why = message(ask('为什么推荐第一款？'))
        assert all(s in why for s in ('5811226841','南京银行','0.37%','2026-12-08'))
        proposal = ask('12月8日全天没空')
        assert '机会是 2026-12-04 16:30' in message(proposal)
        changed = result(ask('确认赎回安排'))['data']
        assert changed['redeem_exceptions'] == {'2026-12-08':None}
        assert not next(r for r in changed['recommendations'] if r['product_code']=='5811225439')['eligible']
        assert not c.get('/bank/wealth',headers=auth).json()['data']['orders']

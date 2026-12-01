import json
from pathlib import Path

import pytest

from bankagent.banking.external_data import StatementStore
from bankagent.banking.travel import Trip
from test_wealth_request import client, message
from test_api_http import chat, login, result
from test_bank_forms import form
from test_wealth import FIELDS, confirm


def sample():
    return json.loads((Path(__file__).resolve().parents[1] / 'examples/旅行账单.json').read_text(encoding='utf-8'))


def test_sample_import_handoff_and_atomic_failure(tmp_path):
    with client(tmp_path) as api:
        path = '/bank/external/travel'
        assert api.get(path).status_code in (401,403)
        auth = login(api)
        assert api.get(path, headers=auth).json() is None
        source = sample()
        for _ in range(2):
            data = api.post(path, headers=auth, json=source).json()
            assert (data['paid'], data['refund'], data['shared'], data['net']) == (236000,20000,60000,156000)
        assert data['rows'][0]['linked'][0]['id'] == 'RF-01'
        source['rows'][-1]['amount_minor'] = 500000
        assert api.post(path, headers=auth, json=source).status_code == 400
        assert api.get(path, headers=auth).json() == data
        confirm(api, auth, form(api, auth,'SAVE_WEALTH_PROFILE', **{**FIELDS,'early_redemption':'可以'}))
        first = chat(api, auth, message='本次理财预算18440.00元')
        assert '18,440' in message(first) and '具体哪一天' in message(first)
        ranked = chat(api, auth, message='12月15日', thread_id=first[0][1]['thread_id'])
        assert result(ranked)['data']['request_answers']['budget_minor'] == 1844000
        assert api.get('/bank/wealth', headers=auth).json()['data']['orders'] == []


@pytest.mark.parametrize('change', [{'original_id':'missing'}, {'date':'2026-10-01'}, {'id':'TR-01'},
                                    {'amount_minor':0}, {'amount_minor':12.6}, {'kind':'应收分摊'}])
def test_invalid_settled_entry(change):
    source = sample()
    source['rows'][-1].update(change)
    with pytest.raises(ValueError):
        Trip.model_validate(source).reconcile()


def test_persistence_scope_and_order(tmp_path):
    source = sample()
    source['rows'].reverse()
    path = tmp_path / 'ledger'
    original = StatementStore(path).travel_snapshot('a','1',Trip.model_validate(source))
    reopened = StatementStore(path)
    assert reopened.travel_snapshot('a','1') == original
    assert reopened.travel_snapshot('b','1') is None
    assert reopened.travel_snapshot('a','2') is None


def test_unclassified_csv_and_old_snapshot_share_the_same_account(tmp_path):
    from desktop.travel import read_statement
    path = '/bank/external/budget-statement'
    daily = read_statement(Path(__file__).resolve().parents[1] / 'examples/日常账单.csv')
    assert all('kind' not in row for row in daily['rows'])
    with client(tmp_path) as api:
        auth = login(api)
        assert api.get(path).status_code in (401, 403)
        api.post('/bank/external/travel', headers=auth, json=sample()).raise_for_status()
        assert api.get(path, headers=auth).json()['change_minor'] == -156000
        for _ in range(2):
            reply = api.post(path, headers=auth, json=daily)
            reply.raise_for_status()
            data = reply.json()
            assert len(data['entries']) == 5
            assert (data['inflow_minor'], data['outflow_minor'], data['change_minor']) == (80000,236000,-156000)
        daily['rows'][-1]['original_id'] = 'missing'
        assert api.post(path, headers=auth, json=daily).status_code == 400
        assert api.get(path, headers=auth).json() == data
        record = {'external_id':'B1','booked_on':'2026-11-16','amount_minor':-12000,
                  'currency':'CNY','merchant':'超市'}
        statements = '/bank/external/statements'
        api.put(statements, headers=auth, json=[record]).raise_for_status()
        queried = api.get(statements, headers=auth, params={'source':'imported','start':'2026-11-01',
                                                           'end':'2026-11-30'}).json()
        assert queried['expense_minor'] == 12000 and queried['rows'][0]['category'] == '未分类'


def test_linked_credit_counts_once_and_pay_can_exceed_expenses(tmp_path):
    from desktop.travel import read_statement
    csv = tmp_path / '流水.csv'
    csv.write_text('日期,摘要,金额,流水号,关联流水号\n2026-11-01,订餐,-12.01,a,\n'
                   '2026-11-02,退款,2.01,b,a\n2026-11-02,工资,+30,c,\n',encoding='utf-8-sig')
    data = Trip.model_validate(read_statement(csv)).reconcile()
    assert (data['inflow_minor'], data['outflow_minor'], data['change_minor']) == (3201,1201,2000)
    assert data['entries'][1]['original_id'] == 'a'


@pytest.mark.parametrize('body',['日期,摘要\n2026-11-01,午餐\n','日期,摘要,金额\n2026-11-01,午餐,12.345\n',
                                 '日期,摘要,金额\n2026-11-01,午餐,\n','日期,摘要,金额\n'])
def test_bad_csv_is_rejected(tmp_path, body):
    from desktop.travel import read_statement
    csv = tmp_path/'账单.csv'
    csv.write_text(body, encoding='utf-8')
    with pytest.raises(ValueError):
        read_statement(csv)

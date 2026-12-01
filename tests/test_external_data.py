from datetime import date

from bankagent.banking import external_data as feeds
from test_api_http import chat, login, result
from test_query_loop import Scripted, answer, call, client_for


def test_scoped_snapshot_and_rollback(tmp_path):
    path = tmp_path / 'unused-ledger'
    store = feeds.StatementStore(path)
    row = feeds.Statement(external_id='a', booked_on='2026-08-03', amount_minor=-1250,
                          merchant='餐厅', category='餐饮', currency='CNY')
    store.replace('a', 'x', 'imported', [row])
    store.replace('a', 'x', 'imported', [row])
    import pytest
    with pytest.raises(ValueError):
        store.replace('a', 'x', 'imported', [row, row])
    reloaded = feeds.StatementStore(path)
    dates = (date(2026, 8, 1), date(2026, 8, 31), 'imported', 'CNY')
    assert reloaded.query('a', 'x', *dates)['expense_minor'] == 1250
    assert reloaded.query('b', 'x', *dates)['count'] == 0
    assert reloaded.query('a', 'y', *dates)['count'] == 0
    assert not path.exists()


def test_external_flow_and_model_tool():
    args = dict(start='2026-09-01', end='2026-09-30', source='demo', category='交通')
    with client_for(Scripted(call('external_statements', args), answer())) as c:
        assert c.get('/bank/external/statements', params=args).status_code in (401, 403)
        auth = login(c)
        assert c.post('/bank/external/statements/demo', headers=auth).json()['records'] > 240
        figures = c.get('/bank/external/statements', params=args, headers=auth).json()
        assert (figures['count'], figures['expense_minor']) == (10, 6000)
        observed = result(chat(c, auth, message='查九月份外部演示流水中交通支出'))
        assert observed['data'] == figures
        response = c.put('/bank/external/statements', headers=auth, json=[{
            'external_id': 'test', 'booked_on': '2026-09-12', 'amount_minor': 450,
            'currency': 'USD', 'category': '退款', 'merchant': '示例'}])
        assert response.status_code == 200
        assert c.get('/bank/external/statements', params={**args,'source':'imported'}, headers=auth).json()['count'] == 0


def test_disclosure_contracts(monkeypatch):
    import json
    product = dict(c_fundcode='5811225439', c_fundname='测试理财', d_cdate='20261126',
                   c_productcode='test-reg', f_netvalue='1.0023')
    def source(url, data=None):
        if url.endswith('queryJylcProductInfo.do'):
            return json.dumps({'RSP_BODY': {'result': [{**product, 'isprivate':'0'}]}})
        if url == feeds.BOCOM:
            return json.dumps({'RSP_BODY': {'result': {'jylcProductBo': product}}})
        if url == feeds.BOC:
            return '<a href="./202505/t20250520_1.html">人民币存款利率表2025-05-20</a>'
        periods = ['三个月','半年','一年','二年','三年','五年']
        return '<tr><td>活期</td><td>0.05</td></tr><tr><td>1.整存整取</td><td></td></tr>' + ''.join(
            f'<tr><td>{term}</td><td>0.95</td></tr>' for term in periods)
    monkeypatch.setattr(feeds, 'fetch_text', source)
    with client_for(Scripted(call('external_product', {'code':'5811225439'}), answer())) as c:
        auth = login(c)
        out = result(chat(c, auth, message='交银5811225439公开净值'))
        assert out['data']['unit_nav'] == '1.0023'
        assert out['data']['as_of'] == '2026-11-26'
        assert c.get('/bank/external/products/1234567890', headers=auth).status_code == 502
        rates = c.get('/bank/external/deposit-rates', headers=auth).json()
        assert rates['annual_percent']['整存整取一年'] == '0.95'


def test_plaid_adapter_pages_and_signed_amounts():
    from decimal import Decimal
    from scripts.sync_plaid_sandbox import fetch_snapshot
    def tx(n, amount, pending=False):
        return dict(transaction_id=str(n), account_id='s1', pending=pending, amount=Decimal(amount),
                    iso_currency_code='USD', date='2026-05-08', name='示例',
                    personal_finance_category={'primary':'FOOD_AND_DRINK'})
    pages = [[tx(1,'1.23'), tx(2,'2.10',True)], [tx(3,'-5.05')]]
    def provider(url, body):
        assert url.startswith('https://sandbox.plaid.com/') and body['options']['account_ids'] == ['s1']
        return {'total_transactions':3, 'transactions': pages[0 if body['options']['offset'] == 0 else 1]}
    data = fetch_snapshot('s1', date(2026,5,1), date(2026,5,31), {}, provider)
    assert [r['amount_minor'] for r in data] == [-123,505]
    assert all(r['category']=='餐饮' for r in data)

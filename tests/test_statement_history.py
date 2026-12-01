from concurrent.futures import ThreadPoolExecutor

from bankagent.banking.external_data import StatementStore
from bankagent.banking.statement_import import StatementImport
from test_api_http import login
from test_wealth_request import client


def row(ref, amount, label='午餐', **extra):
    return dict(id=ref, amount_minor=amount, date='2026-11-18', label=label, **extra)


def batch(*rows):
    return dict(statement={'currency':'CNY','rows':list(rows)})


def test_append_replay_overlap_review_and_cross_file_refund(tmp_path):
    with client(tmp_path) as api:
        url = '/bank/external/budget-statement'
        auth = login(api)
        def ingest(payload):
            response = api.post(url+'/import',headers=auth,json=payload)
            response.raise_for_status()
            return response.json()
        first = batch(row('CSV-2',-2550,generated_id=True),row('CSV-3',-2550,generated_id=True))
        a = ingest(first)
        assert a['added']==2 and a['report']['change_minor']==-5100
        assert ingest(first)['skipped']==2
        next_batch = batch(row('CSV-2',10000,'报酬',generated_id=True),row('P',-2550))
        repeated = ingest(next_batch)
        assert len(repeated['review'])==1 and len(repeated['review'][0]['matches'])==2
        assert api.get(url,headers=auth).json()['change_minor']==-5100
        selected = repeated['review'][0]['matches'][0]
        result = ingest({**next_batch,'choices':{'P':selected}})
        assert (result['added'],result['skipped'],result['report']['change_minor'])==(1,1,4900)
        assert ingest(next_batch)['added']==0
        refund = ingest(batch(row('R',500,'退款',original_id='P')))
        assert refund['report']['change_minor']==5400
        assert refund['report']['entries'][-1]['original_id']==selected
        bad = api.post(url+'/import',headers=auth,json=batch(row('P',-20000)))
        assert bad.status_code==400 and api.get(url,headers=auth).json()==refund['report']
        separate = batch(row('X',-2550),row('Y',5000,'买菜报销'))
        assert ingest({**separate,'choices':{'X':None}})['added']==2


def test_previous_snapshot_concurrency_and_account_isolation(tmp_path):
    path = tmp_path/'old'
    store = StatementStore(path)
    original = StatementImport.model_validate(batch(row('CSV-2',-100))).statement
    store.travel_snapshot('u','a',original)
    def append(amount):
        current = StatementStore(path)
        return current.append_statement('u','a',StatementImport.model_validate(batch(row(str(amount),amount))))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(append,[501,502,501,503]))
    assert sum(x['added'] for x in results)==3
    assert store.travel_snapshot('u','a')['change_minor']==1406
    assert store.travel_snapshot('u','b') is None and store.travel_snapshot('v','a') is None


def test_history_beyond_single_file_limit(tmp_path):
    store = StatementStore(tmp_path/'long')
    data = StatementImport.model_validate(batch(*(row(str(i),5) for i in range(1000))))
    assert store.append_statement('u','a',data)['added']==1000
    more = StatementImport.model_validate(batch(row('last',10)))
    assert store.append_statement('u','a',more)['added']==1
    assert store.travel_snapshot('u','a')['inflow_minor']==5010

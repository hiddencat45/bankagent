"""Original-format adapters, actual SQLite, tool observations and API ownership."""
import base64
from datetime import datetime
from io import BytesIO
import json

import pytest
from fastapi.testclient import TestClient

from bankagent.agent.agent_security import SG_TZ
from bankagent.api.server import create_app
from bankagent.banking.statement_files import parse_file
from test_api_http import chat, login, result
from test_query_loop import Scripted, call, answer


HEADER = '交易时间,交易类型,交易对方,商品,收/支,金额(元),支付方式,当前状态,交易单号,商户单号,原交易单号\n'
CSV = ('微信支付账单明细\n' + HEADER +
       '2026-10-01 12:00:00,商户消费,杭州西湖酒店,住宿,支出,600.00,银行卡,支付成功,wx-a,shop-a,\n'
       '2026-10-02 12:00:00,商户消费,杭州地铁,交通,支出,8.25,零钱,支付成功,wx-b,shop-b,\n'
       '2026-10-02 13:00:00,商户消费,中式餐厅,午餐,支出,35.50,零钱,支付成功,wx-c,shop-c,\n'
       '2026-10-03 12:00:00,商户消费,另一餐厅,晚餐,支出,90.00,零钱,交易关闭,wx-d,shop-d,\n'
       '2026-10-04 12:00:00,退款,杭州西湖酒店,退款,收入,100.00,银行卡,退款成功,refund-a,shop-a,wx-a\n'
       '2026-10-04 13:00:00,转账,姓名：张某 13800000000,个人往来,支出,200.00,零钱,转账成功,wx-e,shop-e,\n').encode()


def client(tmp_path, model=None):
    return TestClient(create_app(demo=True, database_path=tmp_path/'statements.db', query_model=model,
                                clock=lambda:datetime(2026,10,8,12,tzinfo=SG_TZ)), base_url='http://localhost')


def upload(c, auth, content=CSV, name='wechat.csv'):
    response = c.post('/bank/statements/preview', headers=auth,
                      json={'filename':name, 'content_base64':base64.b64encode(content).decode()})
    assert response.status_code == 200, response.text
    return response.json()


def commit(c, auth, preview, decisions=None):
    response = c.post('/bank/statements/confirm', headers=auth,
                      json={'preview_id':preview['preview_id'], 'decisions':decisions or {}})
    assert response.status_code == 200, response.text
    return response.json()


def query(c, auth, **filters):
    response = c.post('/bank/statements/query', headers=auth, json=filters)
    assert response.status_code == 200, response.text
    return response.json()


def test_preview_then_commit_exact_amounts_refunds_and_private_fields(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        preview = upload(c, auth)
        assert preview['source'] == 'wechat' and preview['records'] == 5 and preview['ignored'] == 1
        assert query(c, auth)['count'] == 0
        saved = commit(c, auth, preview)
        data = query(c, auth)
        assert saved['version'] == 1 and data['expense_minor'] == 64375
        assert data['net_expense_minor'] == 54375 and data['cash_change_minor'] == -74375
        assert data['linked_refund_minor'] == 10000 and data['transfer_count'] == 1
        assert commit(c, auth, preview)['added'] == 0
        assert query(c, auth)['dataset_version'] == 1
        raw = json.dumps(data, ensure_ascii=False)
        assert '13800000000' not in raw and 'wx-a' not in raw and 'shop-a' not in raw and '张某' not in raw
        assert all(row['occurred_at'].startswith('2026-') for row in data['rows'])
        assert c.get('/bank/wealth', headers=auth).json()['data']['orders'] == []
    with client(tmp_path) as reopened:
        assert query(reopened, login(reopened))['net_expense_minor'] == 54375


def test_same_price_is_reviewed_not_silently_deduplicated(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        commit(c, auth, upload(c, auth))
        other = CSV.decode().splitlines()[0:2] + [CSV.decode().splitlines()[2].replace('wx-a', 'wx-another').replace('shop-a', 'shop-another')]
        preview = upload(c, auth, ('\n'.join(other)+'\n').encode())
        assert len(preview['review']) == 1
        assert commit(c, auth, preview)['review']
        assert query(c, auth)['count'] == 5
        chosen = {preview['review'][0]['record']['record_id']:None}
        assert commit(c, auth, preview, chosen)['added'] == 1
        assert query(c, auth)['count'] == 6


def test_correction_precedence_version_deletion_and_scope(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        preview = upload(c, auth)
        imported = commit(c, auth, preview)
        row = next(r for r in query(c, auth)['rows'] if r['merchant'] == '中式餐厅')
        response = c.post('/bank/statements/category', headers=auth,
                          json={'record_id':row['record_id'], 'category':'娱乐', 'merchant_rule':True})
        assert response.status_code == 200 and response.json()['version'] == 2
        fixed = query(c, auth, categories=['娱乐'])['rows'][0]
        assert fixed['category_basis'] == '单笔人工纠正'
        original = c.app.state.service.statement_ledger.read('user-001','account-001')[1]
        assert next(r for r in original if r['record_id'] == row['record_id'])['raw']['商品'] == '午餐'
        assert c.get('/bank/statements').status_code in (401,403)
        deleted = c.delete('/bank/statements/batches/'+imported['batch_id'], headers=auth)
        assert deleted.json() == {'deleted':5, 'version':3}
        assert query(c, auth)['count'] == 0


def test_model_loop_multiple_tools_continuation_and_location_evidence(tmp_path):
    model = Scripted(call('statement_overview', {}), call('statement_query', {'period':'全部'}, 'q1'), answer('净消费99999元'),
                     call('statement_query', {'inherit':True, 'city':'杭州'}, 'q2'), answer(),
                     call('statement_query', {'inherit':True, 'categories':['住宿','交通']}, 'q3'), answer(),
                     call('statement_query', {'inherit':True, 'exclude_categories':['住宿']}, 'q4'), answer())
    with client(tmp_path, model) as c:
        auth = login(c)
        commit(c, auth, upload(c, auth))
        first = chat(c, auth, message='帮我梳理下导入的这些收支')
        thread = first[0][1]['thread_id']
        assert len([d for kind,d in first if kind=='card']) == 2
        assert result(first)['operation'] == 'STATEMENT_OVERVIEW'
        assert '99999' not in str(first)  # the financial summary is computed, not model arithmetic
        city = chat(c, auth, thread_id=thread, message='杭州那几天呢')
        assert result(city)['data']['net_expense_minor'] == 50825
        lodging = chat(c, auth, thread_id=thread, message='只比较住店和出行')
        assert result(lodging)['data']['filters']['city'] == '杭州'
        last = chat(c, auth, thread_id=thread, message='剔除住宿以后剩下多少')
        assert result(last)['data']['net_expense_minor'] == 825
        assert json.loads(model.requests[2][-1]['content'])['data']['expense_minor'] == 64375
        assert json.loads(model.requests[5][1]['content'])['statement_context']['city'] == '杭州'
        assert '13800000000' not in json.dumps(model.requests, ensure_ascii=False)


def test_missing_city_and_invalid_filters_are_tool_observations(tmp_path):
    model = Scripted(call('statement_query', {'city':'苏州'}),
                     call('ask_user', {'question':'账单没有苏州地点依据，请告诉我行程日期。'}, 'ask'),
                     call('statement_query', {'inherit':True, 'city':None, 'start':'2026-10-01', 'end':'2026-10-04'}, 'days'), answer())
    with client(tmp_path, model) as c:
        auth = login(c)
        commit(c, auth, upload(c, auth))
        first = chat(c, auth, message='苏州这趟花多少')
        assert first[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        observation = json.loads(model.requests[1][-1]['content'])
        assert observation['data']['needs_clarification']
        followup = chat(c, auth, thread_id=first[0][1]['thread_id'], message='10月1号到4号，按这个期间看')
        assert result(followup)['data']['net_expense_minor'] == 54375


@pytest.mark.parametrize('extension', ['csv', 'xlsx'])
def test_alipay_original_format_and_excel_dates(extension):
    table = [['支付宝交易记录明细'], ['交易时间','交易分类','交易对方','商品说明','收/支','金额','收/付款方式','交易状态','交易订单号','商家订单号'],
             ['2026-10-01 12:00:00','餐饮','餐厅','午饭','支出','12.30','余额宝','交易成功','ali-1','merchant-1'],
             ['2026-10-02 12:00:00','转账','个人','转账','不计收支','15.00','余额','交易成功','ali-2','']]
    if extension == 'csv':
        content = ('\n'.join(','.join(row) for row in table)+'\n').encode('gb18030')
    else:
        from openpyxl import Workbook
        workbook = Workbook()
        for row in table:
            workbook.active.append(row)
        workbook.active.cell(3,1).value = datetime(2026,10,1,12)
        stream = BytesIO()
        workbook.save(stream)
        content = stream.getvalue()
    parsed = parse_file('alipay.'+extension, content)
    assert parsed['source'] == 'alipay' and parsed['rows'][0]['amount_minor'] == 1230
    assert parsed['rows'][0]['occurred_at'] == '2026-10-01T12:00:00'
    assert parsed['rows'][0]['category_basis'] == '平台原始分类'
    assert parsed['rows'][1]['kind'] == 'TRANSFER'


def test_malformed_amount_atomic_preview_and_unlinked_refund(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        bad = c.post('/bank/statements/preview', headers=auth,
                     json={'filename':'bad.csv', 'content_base64':base64.b64encode(CSV.replace(b'8.25',b'8.251')).decode()})
        assert bad.status_code == 400 and query(c, auth)['count'] == 0
        no_original = (CSV.decode().splitlines()[0]+'\n'+HEADER+CSV.decode().splitlines()[6].replace('shop-a','none').replace(',wx-a',',unknown')+'\n').encode()
        commit(c, auth, upload(c, auth, no_original))
        data = query(c, auth)
        assert data['unlinked_refund_count'] == 1 and data['net_expense_minor'] == 0


def test_tool_failure_can_be_corrected_and_deleted_rows_cannot_be_reused(tmp_path):
    model = Scripted(call('statement_query', {'start':'2026-10-04','end':'2026-10-01'}),
                     call('statement_query', {'period':'全部'}, 'retry'), answer(),
                     call('statement_query', {'inherit':True}, 'fresh'), answer())
    with client(tmp_path, model) as c:
        auth = login(c)
        batch = commit(c, auth, upload(c, auth))
        frames = chat(c, auth, message='看看导入的这批账单')
        assert json.loads(model.requests[1][-1]['content'])['status'] == 'REJECTED'
        cards = [d['payload'] for k,d in frames if k=='card' and d.get('type')=='result']
        assert cards[-1]['data']['net_expense_minor'] == 54375
        assert frames[-1][1]['status'] == 'COMPLETED'
        c.delete('/bank/statements/batches/'+batch['batch_id'], headers=auth)
        fresh = chat(c, auth, thread_id=frames[0][1]['thread_id'], message='再算一遍刚才的范围')
        assert result(fresh)['data']['count'] == 0 and result(fresh)['data']['dataset_version'] == 2


def test_preview_cannot_be_confirmed_from_another_account(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        preview = upload(c, auth)
        ledger = c.app.state.service.statement_ledger
        ledger.import_batch('someone-else','other-account',parse_file('same.csv', CSV),confirm=True)
        assert query(c, auth)['count'] == 0
        switched = c.post('/demo/customer-session', headers=auth, json={'customer_ref':'zhang-wei'})
        assert switched.status_code == 200
        other = {'Authorization':'Bearer '+switched.json()['token']}
        assert c.post('/bank/statements/confirm', headers=other, json={'preview_id':preview['preview_id']}).status_code == 409
        assert query(c, other)['count'] == 0


def test_missing_location_stays_clarification_when_model_just_finishes(tmp_path):
    model = Scripted(call('statement_query', {'city':'苏州'}),answer('查询已完成'))
    with client(tmp_path, model) as c:
        auth = login(c)
        commit(c, auth, upload(c, auth))
        frames = chat(c, auth, message='去苏州这趟花多少')
        assert frames[-1][1]['status'] == 'NEEDS_CLARIFICATION'
        assert '请提供行程起止日期' in str(frames)


def test_excess_refunds_are_marked_for_review_not_deducted(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        content = CSV.replace(b'100.00', b'700.00')
        commit(c, auth, upload(c, auth, content))
        data = query(c, auth)
        assert data['net_expense_minor'] == 64375 and data['linked_refund_minor'] == 0
        assert data['unlinked_refund_count'] == 1
        refund = next(r for r in data['rows'] if r['kind']=='REFUND')
        assert '超过原消费金额' in refund['refund_note']


def test_company_city_name_is_not_proof_of_visit(tmp_path):
    with client(tmp_path) as c:
        auth = login(c)
        content = ('微信支付账单\n'+HEADER+'2026-10-01,商户消费,杭州银行,服务费,支出,10,零钱,支付成功,city-name-only,,\n').encode()
        commit(c, auth, upload(c, auth, content))
        assert query(c, auth, city='杭州')['needs_clarification']


def test_transfer_purpose_requires_explicit_confirmation_and_preserves_source(tmp_path):
    with client(tmp_path) as c:
        auth=login(c)
        preview=upload(c,auth)
        commit(c,auth,preview)
        row=next(r for r in query(c,auth)['rows'] if r['kind']=='TRANSFER')
        change={'record_id':row['record_id'],'category':'餐饮'}
        assert c.post('/bank/statements/category',headers=auth,json=change).status_code==200
        assert query(c,auth)['expense_minor']==64375
        assert c.post('/bank/statements/category',headers=auth,json={**change,'as_expense':True}).status_code==200
        data=query(c,auth)
        assert data['expense_minor']==84375 and data['cash_change_minor']==-74375
        assert data['transfer_count']==0
        public=next(r for r in data['rows'] if r['record_id']==row['record_id'])
        assert public['expense_confirmed'] and public['merchant']=='个人转账对方'
        assert '13800000000' not in json.dumps(data,ensure_ascii=False)
        assert commit(c,auth,preview)['added']==0
        assert c.post('/bank/statements/category',headers=auth,json={**change,'as_expense':False}).status_code==200
        assert query(c,auth)['expense_minor']==64375

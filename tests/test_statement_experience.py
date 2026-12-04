from test_personal_statements import client, upload, commit, query
from test_api_http import login, chat
from test_query_loop import Scripted, call, answer


def test_natural_reply_survives_but_invented_amount_falls_back(tmp_path):
    model = Scripted(call('statement_query', {'period':'全部'}),
                     answer('主要是住宿，净消费543.75元。可以展开明细核对退款。'),
                     call('statement_query', {'inherit':True}, 'q2'), answer('净消费99999元。'))
    with client(tmp_path, model) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth))
        frames = chat(api, auth, message='主要花在哪里了')
        assert any('主要是住宿' in str(frame) for frame in frames)
        again = chat(api, auth, thread_id=frames[0][1]['thread_id'], message='再解释一下')
        assert '99999' not in str(again)


def test_keyword_or_search_and_clear_use_real_records(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth))
        selected = query(api, auth, keywords=['酒店', '午餐'])
        assert selected['count'] == 3  # two purchases and their linked refund
        assert selected['net_expense_minor'] == 53550
        assert query(api, auth, keywords=['不存在的商户'])['count'] == 0
        assert query(api, auth, keywords=None)['count'] == 5


def test_product_keyword_includes_linked_refund(tmp_path):
    from test_personal_statements import CSV
    content = CSV.replace('杭州西湖酒店,住宿'.encode(), '示例商户,行李箱'.encode())
    with client(tmp_path) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth, content))
        data = query(api, auth, keywords=['行李箱'])
        assert data['count'] == 2 and data['net_expense_minor'] == 50000


def test_statement_followups_and_evidence_are_available(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication, QPushButton
    from desktop.chat import ChatView
    from bankagent.banking.statement_analysis import analyze, Filters
    from bankagent.banking.statement_files import parse_file
    from test_personal_statements import CSV
    from datetime import date
    app = QApplication.instance() or QApplication([])
    view = ChatView()
    rows = [dict(row, batch_id='b') for row in parse_file('wechat.csv', CSV)['rows']]
    data = analyze(1, rows, Filters(), date(2026,10,8))
    prompts = []
    view.statement_query_requested.connect(prompts.append)
    try:
        view.add_receipt({'operation':'STATEMENT_QUERY','status':'COMPLETED','data':data}, '')
        button = next(b for b in view.findChildren(QPushButton, 'categoryTarget') if b.accessibleName() == '住宿消费明细')
        button.click()
        assert prompts[0]['categories'] == ['住宿']
        assert (prompts[0]['start'], prompts[0]['end']) == ('2026-10-01','2026-10-04')
        assert 'dataset_version' not in prompts[0]
        assert any(b.text() == '数据依据' for b in view.findChildren(QPushButton))
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


def test_grounded_sentences_stream_without_waiting_for_whole_answer(monkeypatch):
    from types import SimpleNamespace
    from bankagent.agent.statement_reply import StatementStream, grounded_reply
    emitted = []
    monkeypatch.setattr('bankagent.agent.progress.validated_segment', emitted.append)
    results = [{'operation':'STATEMENT_QUERY','status':'COMPLETED','data':{
        'count':5,'net_expense_minor':54375,'start':'2026-10-01','end':'2026-10-04',
        'by_category':[], 'scope_note':''}}]
    stream = StatementStream(results)
    stream.feed({'content':'净消费543.'}, SimpleNamespace(calls={}))
    assert not emitted
    stream.feed({'content':'75元。可以展开明细'}, SimpleNamespace(calls={}))
    assert emitted == ['净消费543.75元。']
    stream.feed({'content':'查看依据。净消费5元。'}, SimpleNamespace(calls={}))
    assert emitted[-1] == '可以展开明细查看依据。'
    assert '净消费5元。' != grounded_reply('净消费5元。', results)
    results[0]['data']['rows'] = [{'amount_minor':60000}]
    assert grounded_reply('净消费600元。', results) != '净消费600元。'
    assert grounded_reply('10-01至10-04，净消费543.75元。', results) == '10-01至10-04，净消费543.75元。'


def test_unknown_category_model_proposal_waits_for_user_confirmation(tmp_path):
    import json
    from test_personal_statements import CSV
    class Model(Scripted):
        def complete_tools(self, messages, tools, **kwargs):
            if not self.requests:
                self.requests.append(messages)
                return call('statement_query', {'categories':['待确认']})
            if len(self.requests) == 1:
                self.requests.append(messages)
                row = json.loads(messages[-1]['content'])['data']['rows'][0]
                return call('statement_category_proposal', {'record_id':row['record_id'],
                            'category':'购物', 'merchant_rule':True}, 'proposal')
            return answer('已修改成功')  # server must preserve pending semantics
    with client(tmp_path, Model()) as api:
        auth = login(api)
        content = CSV.replace('中式餐厅,午餐'.encode(), '示例品牌,日用品'.encode())
        commit(api, auth, upload(api, auth, content))
        frames = chat(api, auth, message='帮我判断待分类的商户，先给建议')
        assert '当前尚未保存' in str(frames)
        assert '已修改成功' not in str(frames)
        assert query(api, auth, categories=['待确认'])['count'] == 1
        rows = [d['payload']['data'] for kind,d in frames if kind=='card' and d.get('type')=='result']
        proposal = next(data['category_proposal'] for data in rows if 'category_proposal' in data)
        response = api.post('/bank/statements/category', headers=auth, json=proposal)
        assert response.status_code == 200
        assert query(api, auth, categories=['待确认'])['count'] == 0

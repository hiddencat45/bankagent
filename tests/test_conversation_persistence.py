import json
from test_personal_statements import client, upload, commit, query
from test_api_http import login, chat, result
from test_query_loop import Scripted, call, answer


def test_real_service_restart_restores_query_scope_without_authorization(tmp_path):
    model = Scripted(call('statement_query', {'period':'全部', 'categories':['餐饮']}), answer('餐饮35.50元。'))
    with client(tmp_path, model) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth))
        frames = chat(api,auth,message='查看这份账单的餐饮支出')
        thread = frames[0][1]['thread_id']
        rows = api.get('/agent/conversations',headers=auth).json()['conversations']
        assert rows[0]['thread_id'] == thread
        assert api.get('/agent/conversations').status_code in (401,403)
    model = Scripted(call('statement_query', {'inherit':True,'amount_gt_minor':3000}),answer('餐饮35.50元。'))
    with client(tmp_path, model) as restarted:
        auth = login(restarted)
        from datetime import datetime
        from bankagent.agent.agent_security import SG_TZ
        # Default desktop analysis and simulated banking use different clocks.
        restarted.app.state.service.runtime.statement_tools.clock = lambda:datetime(2026,12,3,tzinfo=SG_TZ)
        restored = restarted.post(f'/agent/conversations/{thread}/restore',headers=auth)
        assert restored.status_code == 200, restored.text
        snapshot = restarted.app.state.service.graph.get_state({'configurable':{'thread_id':thread}})
        assert snapshot.values['authorized'] is False
        assert snapshot.values['challenge_id'] == '' and not snapshot.next
        assert snapshot.values['operation'] == ''
        continued = chat(restarted,auth,thread_id=thread,message='其中超过三十元的呢')
        data = result(continued)['data']
        assert data['filters']['categories'] == ['餐饮'] and data['count'] == 1
        assert data['net_expense_minor'] == 3550
        # The continuation received prior conversational context, not an invented client history.
        assert '餐饮支出' in json.dumps(model.requests[0],ensure_ascii=False)


def test_restore_rejects_existing_authorized_graph_and_reset_erases_archives(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        thread = chat(api,auth,message='查询余额')[0][1]['thread_id']
        service = api.app.state.service
        cfg = {'configurable':{'thread_id':thread}}
        service.graph.update_state(cfg, {'authorized':True,'status':'FAILED','challenge_id':'old-challenge'},
                                   as_node='compose_response')
        new_auth = login(api)
        assert api.post(f'/agent/conversations/{thread}/restore',headers=new_auth).status_code == 409
        assert service.graph.get_state(cfg).values['challenge_id'] == 'old-challenge'
    from fastapi.testclient import TestClient
    from bankagent.api.server import create_app
    with TestClient(create_app(demo=True),base_url='http://localhost') as api:
        auth = login(api)
        chat(api,auth,message='查询余额')
        assert api.get('/agent/conversations',headers=auth).json()['conversations']
        assert api.post('/demo/reset',headers=auth).status_code == 200
        assert api.get('/agent/conversations',headers=login(api)).json()['conversations'] == []


def test_archive_scope_and_pending_transfer_cannot_be_restored(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        frames = chat(api,auth,message='查询余额')
        thread = frames[0][1]['thread_id']
        switched = api.post('/demo/customer-session',headers=auth,json={'customer_ref':'zhang-wei'}).json()
        other = {'Authorization':'Bearer '+switched['token']}
        assert api.get('/agent/conversations',headers=other).json()['conversations'] == []
        assert api.post(f'/agent/conversations/{thread}/restore',headers=other).status_code == 404
    with client(tmp_path) as api:
        auth = login(api)
        # Pending authorizations are absent from persistent archives.
        pending = chat(api,auth,message='给张伟转30元')
        pending_thread = pending[0][1]['thread_id']
        archived = api.get('/agent/conversations',headers=auth).json()['conversations']
        assert all(row['thread_id'] != pending_thread for row in archived)
        assert api.post(f'/agent/conversations/{pending_thread}/restore',headers=auth).status_code == 404


def test_clear_conversations_removes_only_current_account_and_preserves_pending(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth))
        thread = chat(api,auth,message='查看导入账单')[0][1]['thread_id']
        switched = api.post('/demo/customer-session',headers=auth,json={'customer_ref':'zhang-wei'}).json()
        other = {'Authorization':'Bearer '+switched['token']}
        other_thread = chat(api,other,message='查询余额')[0][1]['thread_id']
        auth = login(api)
        service = api.app.state.service
        # Another live login to the same account also owns conversational state.
        sibling_auth = login(api)
        sibling = service.sessions.resolve(sibling_auth['Authorization'])
        service.sessions.register_thread(sibling,thread)
        assert api.delete('/agent/conversations',headers=auth).status_code == 200
        assert api.get('/agent/conversations',headers=auth).json()['conversations'] == []
        assert api.post(f'/agent/conversations/{thread}/restore',headers=auth).status_code == 404
        assert not api.app.state.service.graph.get_state({'configurable':{'thread_id':thread}}).values
        assert thread not in sibling.threads
        assert api.get('/bank/statements',headers=auth).json()['count'] > 0
        assert api.get('/agent/conversations',headers=other).json()['conversations'][0]['thread_id'] == other_thread
        pending = chat(api,auth,message='给张伟转30元')[0][1]['thread_id']
        assert api.delete('/agent/conversations',headers=auth).status_code == 409
        assert api.app.state.service.graph.get_state({'configurable':{'thread_id':pending}}).next


def test_wealth_trial_survives_restart_and_adopts_the_displayed_conditions(tmp_path):
    from test_wealth_request import client as wealth_client
    from test_wealth_plans import prepared, reference
    with wealth_client(tmp_path) as api:
        auth = prepared(api)
        opening = chat(api,auth,message='预算5000元，12月20日要用，费用尽量低')
        thread = opening[0][1]['thread_id']
        trial = chat(api,auth,thread_id=thread,message='如果改成12月15日要用呢')
        before = reference(api, trial)
        assert before['plans']['P1']['trial']['spending_request']['need_on'] == '2026-12-15'
    with wealth_client(tmp_path) as api:
        auth = login(api)
        restored = api.post(f'/agent/conversations/{thread}/restore',headers=auth)
        assert restored.status_code == 200, restored.text
        context = restored.json()['wealth_context']
        assert context['trial']['conditions']['need_on'] == '2026-12-15'
        adopted = chat(api,auth,thread_id=thread,message='采用试算方案')
        after = reference(api, adopted)['plans']['P1']
        assert after['current']['spending_request'] == before['plans']['P1']['trial']['spending_request']
        assert after['previous']['spending_request']['need_on'] == '2026-12-20'
        assert api.get('/bank/wealth',headers=auth).json()['data']['orders'] == []


def test_recent_sidebar_restores_after_actual_local_service_restart(tmp_path, monkeypatch):
    import time
    import base64
    from test_personal_statements import CSV
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication, QMessageBox
    from desktop.app import LocalService
    from desktop.preview import PreviewWindow
    from test_desktop import offline_env
    qt = QApplication.instance() or QApplication([])
    env = {**offline_env(),'BANKAGENT_DB_PATH':str(tmp_path/'desktop.sqlite3')}
    window = None
    def settle(predicate):
        deadline = time.monotonic()+20
        while time.monotonic()<deadline:
            qt.processEvents()
            if predicate(): return
            time.sleep(.01)
        assert predicate(), window.status.text()
    thread = None
    for cycle in range(2):
        service = LocalService(env=env)
        try:
            window = PreviewWindow(service.start()); window.show()
            settle(lambda:not window.busy and window.snapshot is not None)
            if cycle == 0:
                preview = window.client.statement_request('/preview',{'filename':'wechat.csv',
                    'content_base64':base64.b64encode(CSV).decode()})
                window.client.statement_request('/confirm',{'preview_id':preview['preview_id']})
                window.send('查看导入账单')
                settle(lambda:not window.busy and '543.75' in window.conversation.toPlainText())
                thread = window.thread
            else:
                assert window.thread is None
                saved = next(row for row in window.recent_chats.items if row['thread']==thread)
                window.recent_chats.restore(saved)
                settle(lambda:not window.busy and window.thread==thread)
                assert '543.75' in window.conversation.toPlainText()
                assert not window.pending and not window.uncertain
                window.send('查看导入账单')
                settle(lambda:not window.busy and window.last_query=='查看导入账单')
                assert window.thread == thread
                monkeypatch.setattr(QMessageBox,'question',lambda *args:QMessageBox.StandardButton.No)
                window.recent_chats.request_clear()
                assert window.thread == thread and window.client.conversation_list()
                monkeypatch.setattr(QMessageBox,'question',lambda *args:QMessageBox.StandardButton.Yes)
                window.recent_chats.request_clear()
                settle(lambda:not window.busy and window.thread is None)
                assert not window.recent_chats.items and not window.conversation.entries
                assert window.client.conversation_list() == []
                assert window.client.statement_overview()['count'] == 5
        finally:
            if window:
                window.close(); window.deleteLater(); qt.processEvents()
            service.close()

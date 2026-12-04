"""User-facing input, shared titles and full-scope statement chart interactions."""
import threading
from types import SimpleNamespace


def test_enter_sends_shift_enters_newline_and_ime_commit_does_not_send(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from desktop.assistant_space import MessageInput
    app = QApplication.instance() or QApplication([])
    widget = MessageInput()
    sent = []
    widget.returnPressed.connect(lambda:sent.append(widget.text()))
    widget.setText('看看我的消费')
    QTest.keyClick(widget, Qt.Key.Key_Return)
    assert sent == ['看看我的消费']
    QTest.keyClick(widget, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert '\n' in widget.text() and len(sent) == 1
    draft = widget.text()
    app.sendEvent(widget, QInputMethodEvent('拼音', []))
    QTest.keyClick(widget, Qt.Key.Key_Return)
    assert len(sent) == 1 and widget.text() == draft
    app.sendEvent(widget, QInputMethodEvent('', []))
    widget.deleteLater()


def test_title_uses_sanitized_summary_and_retains_previous_on_failure():
    from bankagent.agent.conversation_titles import summarize_title, fallback_title
    captured = []
    class Model:
        def complete_tools(self, messages, tools, **kwargs):
            captured.append(messages)
            return {'content':'“十一月消费与出行开销”'}
    title = summarize_title(Model(), [{'role':'user','text':'查十一月消费 private-marker'}], '已查询账单', '账单分析')
    assert title == '十一月消费与出行开销' and captured
    assert 'private-marker' not in str(captured) and '十一月' in str(captured)
    class Broken:
        def complete_tools(self, *args, **kwargs):
            raise RuntimeError('unavailable')
    assert summarize_title(Broken(), [], '', title) == title
    assert fallback_title({'result':{'operation':'STATEMENT_QUERY','data':{'start':'2026-11-01','end':'2026-11-30'}}}) == '11月消费分析'


def test_category_and_period_controls_keep_source_query_and_use_full_aggregation(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication, QPushButton
    from desktop.statement_visuals import StatementVisuals
    app = QApplication.instance() or QApplication([])
    data = {'start':'2026-11-01','end':'2026-11-30', 'filters':{'categories':['交通'],'merchant':'出行'},
            'net_expense_minor':30000,'count':90,'rows':[{'amount_minor':1000}],
            'by_category':[{'category':'交通','amount_minor':30000}],
            'cash_trend':{'bucket_days':1,'points':[
                {'start':'2026-11-01','end':'2026-11-01','count':45,'net_expense_minor':35000},
                {'start':'2026-11-02','end':'2026-11-02','count':45,'net_expense_minor':-5000}]}}
    widget = StatementVisuals(data)
    selected=[]
    widget.selected.connect(selected.append)
    assert widget.series.values == [35000,-5000]
    widget.findChild(QPushButton,'cumulativeConsumption').click()
    assert widget.series.values == [35000,30000]
    widget.series.activate(1)
    assert (selected[-1]['start'],selected[-1]['end']) == ('2026-11-01','2026-11-02')
    assert '300.00' in widget.series.point_label(1) and selected[-1]['merchant'] == '出行'
    widget.daily.click()
    widget.series.activate(1)
    assert (selected[-1]['start'],selected[-1]['end']) == ('2026-11-02','2026-11-02')
    assert '50.00' in widget.series.point_label(1)
    widget.category_buttons[0].click()
    assert selected[-1]['merchant'] == '出行' and selected[-1]['start'] == '2026-11-01'
    assert selected[-1]['categories'] == ['交通'] and selected[-1]['offset'] == 0
    widget.deleteLater()


def test_background_title_does_not_hold_chat_or_recreate_cleared_history():
    from fastapi.testclient import TestClient
    from bankagent.api.server import create_app
    from test_api_http import login, chat
    entered, release = threading.Event(), threading.Event()
    class Model:
        def complete_tools(self, *args, **kwargs):
            entered.set()
            release.wait(4)
            return {'content':'账户余额与资金安排'}
        def close(self):
            pass
    with TestClient(create_app(demo=True,title_model=Model()),base_url='http://localhost') as api:
        auth=login(api)
        frames=chat(api,auth,message='查询余额')
        assert entered.wait(1) and frames[-1][0]=='done'
        assert api.get('/agent/conversations',headers=auth).json()['conversations'][0]['title']=='账户余额查询'
        assert api.delete('/agent/conversations',headers=auth).status_code==200
        release.set()
    archive=api.app.state.service.conversation_archive
    assert not archive.read('user-001','account-001')

def test_offline_title_follows_the_current_topic_and_week_uses_the_analysis_clock(tmp_path):
    from test_personal_statements import client
    from test_api_http import login, chat
    with client(tmp_path) as api:
        auth = login(api)
        first = chat(api,auth,message='查询余额')
        thread = first[0][1]['thread_id']
        frames = chat(api,auth,thread_id=thread,message='这周的钱主要花在哪？')
        result = next(data['payload'] for event,data in frames if event=='card' and data.get('type')=='result')
        assert (result['data']['start'],result['data']['end']) == ('2026-10-05','2026-10-08')
        rows = api.get('/agent/conversations', headers=auth).json()['conversations']
        assert rows[0]['title']=='本周消费'


def test_latest_title_survives_overlapping_turns():
    from fastapi.testclient import TestClient
    from bankagent.api.server import create_app
    from test_api_http import login, chat
    entered, release = threading.Event(), threading.Event()

    class Model:
        calls = 0

        def complete_tools(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                entered.set()
                release.wait(5)
            return {'content': '首轮余额' if self.calls == 1 else '余额和账单'}

        def close(self):
            pass

    with TestClient(create_app(demo=True, title_model=Model()), base_url='http://localhost') as api:
        auth = login(api)
        first = chat(api, auth, message='查询余额')
        assert entered.wait(1)
        thread = first[0][1]['thread_id']
        chat(api, auth, thread_id=thread, message='本月账单')
        release.set()
    archive = api.app.state.service.conversation_archive
    assert archive.read('user-001', 'account-001', thread)['title'] == '余额和账单'


def test_statement_page_preserves_composition_percentages(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.analysis_views import StatementCharts
    app = QApplication.instance() or QApplication([])
    charts = StatementCharts()
    charts.set_data({'by_category': [{'category': '餐饮', 'amount_minor': 500}]})
    assert '100.0%' in charts.categories.rows[0]['text']
    assert charts.category_layout.indexOf(charts.category_note) >= 0

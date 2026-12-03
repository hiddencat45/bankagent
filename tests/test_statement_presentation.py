"""One trusted query, with presentation chosen for the actual question."""
from copy import deepcopy
from datetime import date

import pytest

from bankagent.banking.statement_analysis import analyze, Filters
from bankagent.banking.statement_files import parse_file
from test_personal_statements import CSV, client, upload, commit
from test_api_http import login, chat, result
from test_query_loop import Scripted, call, answer


def test_agent_presentation_does_not_change_or_inherit_filters(tmp_path):
    model = Scripted(call('statement_query', {'period':'全部','view':'trend'}), answer(),
                     call('statement_query', {'inherit':True,'categories':['餐饮']}), answer())
    with client(tmp_path,model) as api:
        auth = login(api)
        commit(api,auth,upload(api,auth))
        first = chat(api,auth,message='看看这份账单的收支趋势')
        data = result(first)['data']
        assert data['view'] == 'trend' and data['net_expense_minor'] == 54375
        assert 'view' not in data['filters']
        second = result(chat(api,auth,thread_id=first[0][1]['thread_id'],message='那餐饮呢'))['data']
        assert second['view'] == 'auto' and second['net_expense_minor'] == 3550
        assert second['filters']['categories'] == ['餐饮']
        assert 'view' not in second['filters']


def test_income_summary_selects_income_instead_of_net_consumption(tmp_path):
    model = Scripted(call('statement_query',{'period':'全部','view':'summary','metric':'inflow_minor'}),
                     answer('总流入100元。'))
    with client(tmp_path,model) as api:
        auth = login(api); commit(api,auth,upload(api,auth))
        data = result(chat(api,auth,message='这份账单总共流入多少钱'))['data']
        assert data['metric'] == 'inflow_minor' and data['inflow_minor'] == 10000
        assert 'metric' not in data['filters']


@pytest.mark.parametrize('view,category_count,trend_count,table_visible', [
    ('summary',0,0,False), ('categories',1,0,False), ('trend',0,1,False),
    ('details',0,0,True), ('auto',1,0,False),
])
def test_chat_only_renders_requested_evidence(monkeypatch, view, category_count,trend_count,table_visible):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication,QTableWidget,QPushButton,QLabel
    from desktop.chat import ChatView
    from desktop.charts import BarChart,TrendChart
    app = QApplication.instance() or QApplication([])
    data = analyze(1,parse_file('wechat.csv',CSV)['rows'],Filters(),date(2026,10,8))
    data['view'] = view
    widget = ChatView(); widget.resize(760,700); widget.show()
    try:
        widget.add_message('assistant','这是本次查询的结果。')
        widget.add_receipt({'operation':'STATEMENT_QUERY','status':'COMPLETED','data':data},'')
        app.processEvents()
        assert len(widget.findChildren(BarChart)) == category_count
        assert len(widget.findChildren(TrendChart)) == trend_count
        assert widget.findChild(QTableWidget).isVisible() is table_visible
        button = widget.findChild(QPushButton,'statementFullAnalysis')
        received = []
        widget.statement_opened.connect(received.append)
        button.click()
        assert received == [data['filters']]
        widget.mark_statement_version(2)
        assert '历史分析' in widget.findChild(QLabel,'statementDatasetState').text()
    finally:
        widget.close(); widget.deleteLater(); app.processEvents()


def test_empty_and_single_category_results_stay_light(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication,QLabel
    from desktop.chat import ChatView
    from desktop.charts import BarChart,TrendChart
    app = QApplication.instance() or QApplication([])
    widget = ChatView()
    try:
        for rows in ([], parse_file('wechat.csv',CSV)['rows'][2:3]):
            widget.clear()
            data = analyze(1,rows,Filters(),date(2026,10,8))  # Old receipts omit view.
            widget.add_receipt({'operation':'STATEMENT_QUERY','status':'COMPLETED','data':deepcopy(data)},'')
            assert not widget.findChildren(BarChart) and not widget.findChildren(TrendChart)
            if not rows:
                assert widget.findChild(QLabel,'statementMetric') is None
                assert any('没有匹配' in label.text() for label in widget.findChildren(QLabel))
    finally:
        widget.close(); widget.deleteLater(); app.processEvents()


def test_final_answer_uses_last_query_and_keeps_prior_query_collapsed(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication,QPushButton,QWidget
    from desktop.chat import ChatView
    from desktop.charts import BarChart
    app = QApplication.instance() or QApplication([])
    rows = parse_file('wechat.csv',CSV)['rows']
    first = analyze(1,rows,Filters(categories=['餐饮']),date(2026,10,8))
    last = analyze(1,rows,Filters(),date(2026,10,8))
    receipts = [{'operation':'STATEMENT_QUERY','status':'COMPLETED','data':data} for data in (first,last)]
    widget = ChatView(); widget.resize(800,800); widget.show()
    try:
        events = [('message',{'text':'净消费543.75元。'})]
        events += [('card',{'type':'result','payload':r}) for r in receipts]
        widget.add_turn(events,lambda r:'')
        app.processEvents()
        main = widget.rows[0][1].findChild(BarChart)
        assert main is not None and len(main.rows) == 3
        earlier = widget.findChild(QPushButton,'previousStatementEvidence')
        assert earlier is not None and not widget.findChild(QWidget,'statementIntermediateContent').isVisible()
        earlier.click(); app.processEvents()
        assert widget.findChild(QWidget,'statementIntermediateContent').isVisible()
    finally:
        widget.close(); widget.deleteLater(); app.processEvents()

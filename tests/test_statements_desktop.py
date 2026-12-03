"""Real HTTP/SQLite and Qt file drops; synthetic data, no live model."""
import time
import pytest

from desktop.app import LocalService
from test_desktop import offline_env
from test_personal_statements import CSV


@pytest.mark.parametrize('question', ['查看导入账单', ''])
def test_drop_preview_cancel_confirm_chart_details_and_account_isolation(tmp_path, monkeypatch, question):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication, QPushButton, QTableWidget, QLabel
    from desktop.analysis_views import StatementCharts
    from desktop.preview import PreviewWindow
    from desktop.statements import ImportDialog
    qt = QApplication.instance() or QApplication([])
    service = LocalService(env={**offline_env(), 'BANKAGENT_DB_PATH':str(tmp_path/'bank.sqlite3')})
    path = tmp_path/'wechat.csv'
    path.write_bytes(CSV)
    window = None
    decisions = [False, True]
    previews = []
    timer = QTimer()

    def confirm():
        dialog = window.statement_controller.review if window else None
        if isinstance(dialog, ImportDialog):
            previews.append(dialog.preview['records'])
            assert qt.activeModalWidget() is None
            if decisions.pop(0):
                window.busy = True
                dialog.confirm()
                assert window.statement_controller.review is dialog
                assert window.client.statement_request('/query', {})['count'] == 0
                window.busy = False
                dialog.confirm()
            else:
                dialog.reject()

    def wait(predicate):
        until = time.monotonic()+25
        while time.monotonic() < until:
            qt.processEvents()
            if predicate():
                return
            time.sleep(.01)
        assert predicate(), window.status.text()

    def drop():
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        enter = QDragEnterEvent(QPoint(10,10), Qt.DropAction.CopyAction, mime,
                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        qt.sendEvent(window.input.viewport(), enter)
        assert enter.isAccepted()
        event = QDropEvent(QPointF(10,10), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        qt.sendEvent(window.input.viewport(), event)
        assert event.isAccepted()

    try:
        window = PreviewWindow(service.start())
        window.show()
        wait(lambda:not window.busy and window.snapshot is not None)
        balance = window.balance_value.text()
        window.toggle_assistant(True)
        timer.timeout.connect(confirm)
        timer.start(20)
        drop()
        assert not window.busy and window.statement_controller.path == path
        assert window.client.statement_request('/query', {})['count'] == 0
        window.send(question)
        wait(lambda:not window.busy and len(previews)==1)
        assert window.client.statement_request('/query', {})['count'] == 0
        drop()
        window.send(question)
        wait(lambda:not window.busy and '543.75' in window.conversation.toPlainText())
        assert '离线演示' in window.assistant_box.context.text()
        assert previews == [5,5] and not decisions
        assert str(path) not in window.input.text()
        assert window.balance_value.text() == balance and window.wealth_page.data['orders'] == []
        charts = window.conversation.findChild(StatementCharts)
        assert len(charts.categories.rows) == 3
        assert sum(p['count'] for p in charts.trend.points) == 5
        assert sum(p['cash_change_minor'] for p in charts.trend.points) == -74375
        charts.setCurrentIndex(1)
        charts.mode.setCurrentIndex(1)
        qt.processEvents()
        assert charts.trend.isVisible() and charts.trend.net
        window.statement_nav.click()
        wait(lambda:not window.busy and window.statement_page.data is not None)
        page = window.statement_page
        assert page.chart.trend.points == charts.trend.points
        window.resize(1040, 720)
        for _ in range(8):
            qt.processEvents()
        assert page.scroll.horizontalScrollBar().maximum() == 0
        assert page.chart.geometry().bottom() < page.note.geometry().top()
        assert page.scroll.verticalScrollBar().maximum() > 0
        page.chart.setCurrentIndex(1)
        assert page.chart.trend.isVisible()
        window.home_nav.click()
        button = next(b for b in window.conversation.findChildren(QPushButton) if '明细与依据' in b.text())
        button.click()
        qt.processEvents()
        table = window.conversation.findChild(QTableWidget)
        assert table.isVisible() and table.rowCount() == 5
        assert any('规则' in table.item(i,4).text() for i in range(table.rowCount()))
        window.send('查看导入账单')
        wait(lambda:not window.busy and '这份账单的支出主要在' in window.conversation.toPlainText())
        assert window.pending is None
        old_thread = window.thread
        window.new_chat()
        assert window.thread is None and window.recent_chats.items
        batch = window.client.statement_overview()['imports'][0]['id']
        window.latest_statement_version = window.client.statement_delete_batch(batch)['version']
        window.recent_chats.restore(window.recent_chats.items[0])
        assert window.thread == old_thread
        assert '543.75' in window.conversation.toPlainText()
        assert window.statement_controller.path is None
        assert any('依据已变化' in note.text() for note in window.conversation.findChildren(QLabel, 'statementDatasetState'))
        original_account = window.snapshot['current_account_ref']
        other = next(a['account_ref'] for a in window.snapshot['accounts'] if a['account_ref'] != original_account)
        window.choose_context('account',other)
        wait(lambda:not window.busy and window.snapshot is not None and window.snapshot['current_account_ref'] == other)
        assert window.client.statement_request('/query', {})['count'] == 0
        assert '543.75' not in window.conversation.toPlainText()
    finally:
        timer.stop()
        if window:
            window.close()
            window.deleteLater()
            qt.processEvents()
        service.close()


def test_refund_only_negative_net_is_rendered(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from datetime import date
    from PySide6.QtWidgets import QApplication, QLabel
    from desktop.chat import ChatView
    from bankagent.banking.statement_files import parse_file
    from bankagent.banking.statement_analysis import analyze, Filters
    qt = QApplication.instance() or QApplication([])
    rows = parse_file('wechat.csv', CSV)['rows']
    data = analyze(1,rows,Filters(start=date(2026,10,4),end=date(2026,10,4)),date(2026,10,8))
    assert data['net_expense_minor'] == -10000
    chat = ChatView()
    try:
        chat.add_receipt({'operation':'STATEMENT_QUERY','status':'COMPLETED','data':data}, '')
        assert any('-100.00' in l.text() for l in chat.findChildren(QLabel))
        chat.mark_statement_version(2)
        assert '依据已变化' in chat.findChild(QLabel,'statementDatasetState').text()
        chat.clear()
        assert chat.statement_version == 0
    finally:
        chat.close()
        chat.deleteLater()
        qt.processEvents()

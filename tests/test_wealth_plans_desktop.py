"""Native controls -> real TCP service -> isolated SQLite -> native plan display."""
import time

from desktop.app import LocalService
from test_desktop import offline_env


def test_desktop_product_question_plan_trial_and_adoption(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication, QLabel
    from desktop.preview import PreviewWindow
    app = QApplication.instance() or QApplication([])
    service = LocalService(env={**offline_env(), 'BANKAGENT_COURSE_REPLAY': '1',
                                'BANKAGENT_DB_PATH': str(tmp_path/'plans.sqlite3')})
    window = None
    try:
        window = PreviewWindow(service.start())
        window.resize(1280, 900)
        window.show()

        def settle():
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                app.processEvents()
                if not window.busy and window.snapshot is not None and window.wealth_page.data is not None:
                    app.processEvents()  # Account refresh may be queued after the response.
                    if not window.busy:
                        return
                time.sleep(.01)
            raise AssertionError(window.status.text() + '\n' + window.history.toPlainText())

        settle()
        before = window.client.wealth()
        original_thread = window.thread
        window.wealth_nav.click()
        product_index = next(i for i,p in enumerate(window.wealth_page.data['products']) if p['code']=='5811225439')
        window.wealth_page.products.selectRow(product_index)
        window.wealth_page.ask_product.click()
        assert window.workspace.currentWidget() is window.assistant_box
        assert '5811225439' in window.input.text() and '微众银行' in window.input.text()
        assert window.thread == original_thread and not window.busy
        window.toggle_assistant(True)

        def ask(text, expected):
            old = len(window.conversation.transcript)
            window.input.setText(text)
            window.send()
            settle()
            fresh = '\n'.join(window.conversation.transcript[old:])
            assert expected in fresh, fresh
            assert window.pending is None

        ask('5811225439 周五下班后赎回，周末能用到这笔钱吗？', '不能按当周周末')
        assert not window.wealth_page.questionnaire.isVisible()
        ask('我有5000元，12月20日交学费，想比较稳一点', '提前办理赎回')
        ask('可以提前赎回，已预留备用金，无压力，能接受小幅亏损，有经验，不会影响生活或还款', '资金计划 P1')
        ask('如果改成12月15日要用呢？', '临时试算；当前已确认方案未改变')
        panel = window.wealth_page.plan_panel
        assert panel.context['mode'] == 'trial'
        assert panel.context['current']['conditions']['need_on'] == '2026-12-20'
        assert panel.context['trial']['conditions']['need_on'] == '2026-12-15'
        assert panel.table.rowCount() > 0
        assert any('临时试算；当前已确认方案未改变' in label.text()
                   for label in window.conversation.findChildren(QLabel))
        window.conversation.grab().save(str(tmp_path/'trial.png'))
        ask('就按15日', '上一已确认方案已保留')
        assert panel.context['previous']['conditions']['need_on'] == '2026-12-20'
        panel.version.setCurrentIndex(panel.version.findData('previous'))
        assert '2026-12-20' in panel.summary.text()
        ask('查看当前方案', '2026-12-15')
        assert panel.version.currentData() == 'current'
        assert '2026-12-15' in panel.summary.text()
        ask('查看上一方案', '2026-12-20')
        assert panel.version.currentData() == 'previous'
        assert '2026-12-20' in panel.summary.text()
        ask('为什么推荐第一款？', '条款依据')
        ask('停止理财推荐', '已停止理财推荐')
        ask('查询余额', '账户余额')
        after = window.client.wealth()
        assert after['orders'] == before['orders'] == []
        assert after['available_minor'] == before['available_minor']
        assert after['profile'] is None
    finally:
        if window:
            window.close()
            app.processEvents()
        service.close()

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
        for _ in range(8):
            app.processEvents()
        catalog = window.wealth_page.products
        assert catalog.cards[0].geometry().bottom() < catalog.previous.geometry().top()
        for card in catalog.cards:
            from PySide6.QtWidgets import QPushButton
            assert all(b.height() >= 20 for b in card.findChildren(QPushButton))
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
        panel.charts.select_code('5811225439')
        assert panel.charts.timeline.data['deadline'] == '2026-12-15'
        assert panel.charts.timeline.data['paths']
        assert len(panel.rows) > 0 and panel.card_box.count() > 0
        assert any('临时试算；当前已确认方案未改变' in label.text()
                   for label in window.conversation.findChildren(QLabel))
        window.wealth_page.show_section(False)
        window.home_nav.click()
        next(b for b in window.conversation.findChildren(QPushButton)
             if b.text() == '查看完整资金计划 →').click()
        assert window.wealth_page.plan_tab.isChecked() and panel.isVisible()
        assert panel.historical and panel.view == 'current'
        assert panel.context['current']['conditions']['need_on'] == '2026-12-20'
        panel.charts.select_code('5811225439')
        assert panel.charts.timeline.data['deadline'] == '2026-12-20'
        assert not panel.edit.isEnabled() and not panel.adopt.isEnabled()
        panel.return_latest.click()
        assert not panel.historical and panel.view == 'trial' and panel.adopt.isEnabled()
        trial_link = [b for b in window.conversation.findChildren(QPushButton)
                      if b.text() == '查看完整资金计划 →'][-1]
        window.open_wealth_receipt('orders', {})
        assert window.wealth_page.simulation_toggle.isChecked()
        assert window.wealth_page.tabs.currentIndex() == 3 and window.wealth_page.orders.isVisible()
        window.wealth_page.simulation_toggle.setChecked(False)
        window.open_wealth_receipt('plan', {})
        assert not window.wealth_page.simulation_toggle.isChecked()
        assert not window.wealth_page.demo_assets.isVisible()
        window.conversation.grab().save(str(tmp_path/'trial.png'))
        window.wealth_nav.click()
        assert panel.isVisible() and panel.adopt.isEnabled()
        window.resize(1040, 720)
        for _ in range(8):
            app.processEvents()
        assert window.main_scroll.horizontalScrollBar().maximum() == 0
        panel.chart_toggle.click()
        panel.charts.setCurrentIndex(1)
        for _ in range(8):
            app.processEvents()
        assert panel.charts.isVisible()
        assert window.main_scroll.horizontalScrollBar().maximum() == 0
        first_card = panel.card_box.itemAt(0).widget()
        assert all(label.height() > 0 for label in first_card.findChildren(QLabel))
        assert all(first_card.rect().contains(button.geometry()) for button in first_card.findChildren(QPushButton))
        panel.adopt.click()
        settle()
        assert '上一已确认方案已保留' in window.conversation.toPlainText()
        assert panel.context['previous']['conditions']['need_on'] == '2026-12-20'
        trial_link.click()
        assert panel.historical and panel.view == 'trial'
        assert not panel.adopt.isEnabled() and not panel.discard.isEnabled()
        panel.return_latest.click()
        assert not panel.historical and panel.context['current']['conditions']['need_on'] == '2026-12-15'
        panel.versions.setCurrentIndex(next(i for i in range(panel.versions.count()) if panel.versions.tabData(i)=='previous'))
        assert '2026-12-20' in panel.summary.text()
        ask('查看当前方案', '2026-12-15')
        assert panel.view == 'current'
        assert '2026-12-15' in panel.summary.text()
        ask('查看上一方案', '2026-12-20')
        assert panel.view == 'previous'
        assert '2026-12-20' in panel.summary.text()
        latest_card = window.conversation.rows[-1][1]
        assert any('上一方案（历史结果）' in label.text() for label in latest_card.findChildren(QLabel))
        assert any('2026-12-20' in label.text() for label in latest_card.findChildren(QLabel))
        ask('为什么推荐第一款？', '条款依据')
        ask('停止理财推荐', '已停止理财推荐')
        ask('查询余额', '账户余额')
        after = window.client.wealth()
        assert after['orders'] == before['orders'] == []
        assert after['available_minor'] == before['available_minor']
        assert after['profile'] is None
        window.new_chat()
        window.wealth_nav.click()
        window.wealth_page.plan_tab.click()
        assert panel.context is None and panel.latest_context is None
        assert panel.charts.rows == [] and not panel.chart_toggle.isChecked()
        assert window.wealth_page.start_interview.isVisible()
    finally:
        if window:
            window.close()
            app.processEvents()
        service.close()

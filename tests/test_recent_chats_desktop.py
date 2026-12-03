"""Restore real conversation plans and execute only the displayed trial."""
from copy import deepcopy
import time

from desktop.app import LocalService
from test_desktop import offline_env


def test_restore_plans_adopt_discard_and_no_plan_session(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.preview import PreviewWindow
    app = QApplication.instance() or QApplication([])
    service = LocalService(env={**offline_env(), 'BANKAGENT_COURSE_REPLAY':'1',
                                'BANKAGENT_DB_PATH':str(tmp_path/'recent.sqlite3')})
    window = None
    try:
        window = PreviewWindow(service.start())
        window.show()

        def settle():
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                app.processEvents()
                if not window.busy and window.snapshot is not None and window.wealth_page.data is not None:
                    app.processEvents()
                    if not window.busy:
                        return
                time.sleep(.01)
            raise AssertionError(window.status.text())

        def ask(text):
            window.home_nav.click()
            window.send(text)
            settle()

        def restore(thread):
            window.recent_chats.restore(next(i for i in window.recent_chats.items if i['thread']==thread))
            window.open_wealth_receipt('plan', {})
            assert window.thread == thread

        settle()
        panel = window.wealth_page.plan_panel
        ask('我有5000元，12月20日交学费，想比较稳一点')
        ask('可以提前赎回，已预留备用金，无压力，能接受小幅亏损，有经验，不会影响生活或还款')
        original = deepcopy(panel.context)
        ask('如果改成12月15日要用呢？')
        first = window.thread
        # Saving while looking at an old receipt must keep the latest trial.
        panel.set_context(original, historical=True)
        assert panel.historical and not panel.adopt.isEnabled()
        window.new_chat()
        ask('我有8000元，12月25日交学费，想比较稳一点')
        ask('可以提前赎回，已预留备用金，无压力，能接受小幅亏损，有经验，不会影响生活或还款')
        ask('如果改成12月22日要用呢？')
        second = window.thread
        restore(first)
        assert panel.context['trial']['conditions']['budget_minor'] == 500000
        assert panel.context['trial']['conditions']['need_on'] == '2026-12-15'
        assert panel.latest_context == panel.context and panel.adopt.isEnabled()
        displayed = deepcopy(panel.context['trial']['conditions'])
        panel.adopt.click()
        settle()
        assert panel.context['current']['conditions'] == displayed
        assert panel.context['previous']['conditions']['need_on'] == '2026-12-20'
        restore(second)
        assert panel.context['trial']['conditions']['budget_minor'] == 800000
        assert panel.context['trial']['conditions']['need_on'] == '2026-12-22'
        panel.discard.click()
        settle()
        assert not panel.context.get('trial')
        assert panel.context['current']['conditions']['need_on'] == '2026-12-25'
        restore(first)
        assert panel.context['current']['conditions'] == displayed
        assert not panel.context.get('trial') and not panel.adopt.isEnabled()
        window.new_chat()
        ask('查询余额')
        plain = window.thread
        restore(second)
        restore(plain)
        assert panel.context is None and panel.latest_context is None
        assert not panel.adopt.isEnabled() and not panel.discard.isEnabled()
        assert panel.charts.rows == []
        assert window.client.wealth()['orders'] == []
    finally:
        if window:
            window.close()
            window.deleteLater()
            app.processEvents()
        service.close()

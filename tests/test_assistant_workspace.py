"""Four-area navigation, same conversation and actual statement mutations."""
import base64
import time
import threading

from desktop.app import LocalService
from test_desktop import offline_env
from test_personal_statements import CSV


def test_four_areas_statement_correction_delete_and_shared_chat(tmp_path,monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication,QPushButton,QLabel,QInputDialog,QMessageBox
    from desktop.preview import PreviewWindow
    qt=QApplication.instance() or QApplication([])
    service=LocalService(env={**offline_env(),'BANKAGENT_DB_PATH':str(tmp_path/'workspace.sqlite3')})
    w=None
    timer=QTimer()
    dialogs=[]

    def wait(predicate):
        end=time.monotonic()+25
        while time.monotonic()<end:
            qt.processEvents()
            if predicate():return
            time.sleep(.01)
        assert predicate(),w.status.text()

    def choose():
        dialog=qt.activeModalWidget()
        if isinstance(dialog,QInputDialog):
            dialogs.append('category')
            dialog.setTextValue('娱乐')
            dialog.accept()
        elif isinstance(dialog,QMessageBox):
            if dialog.windowTitle()=='保存分类':
                dialogs.append('merchant-rule')
                next(b for b in dialog.buttons() if b.text()=='相同商户也这样分类').click()
            elif dialog.windowTitle()=='删除导入批次':
                dialogs.append('delete')
                dialog.button(QMessageBox.StandardButton.Yes).click()

    try:
        w=PreviewWindow(service.start());w.show()
        wait(lambda:not w.busy and w.snapshot is not None)
        assert w.workspace.currentWidget() is w.assistant_box and w.home_nav.isChecked()
        assert [b.text() for b in w.findChildren(QPushButton,'navigation')] == ['主页','账单分析','理财推荐','账户']
        assert not w.go_transfer.isVisible() and not w.orb.isVisible()
        w.statement_nav.click()
        wait(lambda:not w.busy and w.statement_page.data is not None)
        assert w.statement_page.table.rowCount()==0
        assert '还没有账单' in w.statement_page.coverage.text() and w.statement_page.import_button.isEnabled()
        assert w.wealth_page.data['orders']==[]
        # A navigation click during the account refresh must load after it finishes.
        gate=threading.Event()
        original=w.client.workspace_overview
        def delayed():
            gate.wait(5)
            return original()
        monkeypatch.setattr(w.client,'workspace_overview',delayed)
        w.home_nav.click();w.statement_page.clear();w.load_accounts()
        w.statement_nav.click()
        assert w._statement_to_load is not None
        gate.set()
        wait(lambda:not w.busy and w.statement_page.data is not None)
        monkeypatch.setattr(w.client,'workspace_overview',original)
        p=w.client.statement_request('/preview',{'filename':'synthetic.csv','content_base64':base64.b64encode(CSV).decode()})
        w.client.statement_request('/confirm',{'preview_id':p['preview_id']})
        w.home_nav.click();w.send('查看导入账单')
        wait(lambda:not w.busy and '543.75' in w.conversation.toPlainText())
        thread,transcript=w.thread,w.conversation.toPlainText()
        details=w.conversation.findChild(QPushButton,'statementFullAnalysis')
        assert details is not None
        details.click()
        wait(lambda:not w.busy and w.statement_page.data and w.statement_page.table.rowCount()==5)
        page=w.statement_page
        assert page.metrics['net_expense_minor'].text()=='¥ 543.75'
        assert page.batches.count()==1
        index=next(i for i,r in enumerate(page.data['rows']) if r['merchant']=='中式餐厅')
        page.table.selectRow(index)
        timer.timeout.connect(choose);timer.start(20)
        page.correct.click()
        wait(lambda:not w.busy and page.overview['dataset_version']==2)
        assert next(r for r in page.data['rows'] if r['merchant']=='中式餐厅')['category']=='娱乐'
        assert dialogs==['category','merchant-rule']
        assert any('依据已变化' in n.text() for n in w.conversation.findChildren(QLabel,'statementDatasetState'))
        page.ask.click()
        assert w.workspace.currentWidget() is w.assistant_box
        assert '2026-10-01 至 2026-10-04' in w.input.text()
        assert w.thread==thread and w.conversation.toPlainText()==transcript
        w.wealth_nav.click()
        assert w.pages.currentWidget() is w.wealth_page and w.wealth_nav.isChecked()
        assert not w.wealth_page.demo_assets.isVisible() and not w.wealth_page.buy.isVisible()
        w.wealth_page.simulation_toggle.click()
        assert w.wealth_page.demo_assets.isVisible() and w.wealth_page.buy.isVisible()
        w.wealth_page.simulation_toggle.click()
        w.account_nav.click()
        assert w.account_navigation.isVisible() and w.go_transfer.isVisible()
        w.home_nav.click()
        assert w.thread==thread and w.conversation.toPlainText()==transcript
        w.statement_nav.click()
        wait(lambda:not w.busy)
        page.manage.click()
        assert page.delete.isVisible()
        page.delete.click()
        wait(lambda:not w.busy and page.overview['dataset_version']==3)
        assert page.table.rowCount()==0 and page.metrics['net_expense_minor'].text()=='¥ 0.00'
        assert dialogs[-1]=='delete'
        w.home_nav.click()
        assert w.assistant_box.dataset_hint.text()=='还没有导入账单'
        assert w.thread==thread
        assert w.wealth_page.data['orders']==[] and w.balance_value.text()=='¥ 5,000.00'
    finally:
        timer.stop()
        if w:w.close();w.deleteLater();qt.processEvents()
        service.close()

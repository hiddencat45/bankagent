"""Natural category request -> review card -> explicit click -> versioned ledger."""
import base64
import socket
import threading
import time

import uvicorn
from bankagent.api.server import create_app
from test_personal_statements import CSV
from test_query_loop import Scripted, call, answer


def test_category_confirmation_and_stale_feedback_in_native_window(tmp_path,monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication, QPushButton
    from desktop.preview import PreviewWindow
    qt=QApplication.instance() or QApplication([])
    model=Scripted()
    app=create_app(demo=True,query_model=model,database_path=tmp_path/'category.sqlite3')
    server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
    listener=socket.socket()
    listener.bind(('127.0.0.1',0))
    port=listener.getsockname()[1]
    runner=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True)
    runner.start()
    window=None
    def wait(predicate):
        until=time.monotonic()+15
        while time.monotonic()<until:
            qt.processEvents()
            if predicate():
                return
            time.sleep(.01)
        assert predicate(), window.status.text() if window else 'server'
    try:
        wait(lambda:server.started)
        window=PreviewWindow(f'http://127.0.0.1:{port}')
        window.resize(1280,900)
        window.show()
        wait(lambda:not window.busy and window.snapshot is not None)
        invalid=tmp_path/'invalid.csv'
        invalid.write_text('这不是原始账单',encoding='utf-8')
        window.statement_controller.open_files([str(invalid)])
        assert not window.busy
        window.send('分析附件')
        wait(lambda:not window.busy)
        assert '文件格式' in window.status.text()
        assert not window.blocked and not window.uncertain and window.input.isEnabled()
        assert window.client.statement_overview()['dataset_version']==0
        window.statement_controller.clear()
        window.run('statement_imported',lambda:window.client.statement_request('/confirm',{'preview_id':'expired'}))
        wait(lambda:not window.busy)
        assert '预览已失效' in window.status.text()
        assert not window.blocked and window.assistant_box.import_statements.isEnabled()
        preview=window.client.statement_request('/preview',{'filename':'synthetic.csv','content_base64':base64.b64encode(CSV).decode()})
        window.client.statement_request('/confirm',{'preview_id':preview['preview_id']})
        before=window.client.statement_request('/query',{})
        row=next(r for r in before['rows'] if r['merchant']=='杭州西湖酒店' and r['kind']=='EXPENSE')
        proposal={'record_id':row['record_id'],'category':'餐饮','merchant_rule':True}
        model.answers=[call('statement_query',{'period':'全部','merchant':'杭州西湖酒店'}),
                       call('statement_category_proposal',proposal,'c2'),answer()]
        window.send('把杭州西湖酒店这个商户以后改成餐饮')
        wait(lambda:not window.busy)
        button=window.conversation.findChild(QPushButton,'confirmStatementCategory')
        assert button and button.isEnabled()
        assert window.client.statement_overview()['dataset_version']==1
        for _ in range(8):
            qt.processEvents()
            time.sleep(.02)
        window.grab().save(str(tmp_path/'category-review.png'))
        button.click()
        wait(lambda:not window.busy and window.client.statement_overview()['dataset_version']==2)
        assert not button.isEnabled()
        assert '已保存分类「餐饮」' in '\n'.join(window.conversation.transcript)
        for _ in range(8):
            qt.processEvents()
            time.sleep(.02)
        window.grab().save(str(tmp_path/'category-saved.png'))
        window.correct_statement({**proposal,'expected_version':1})
        wait(lambda:not window.busy)
        assert '账单数据已变化' in window.status.text()
        assert not window.blocked and not window.pending
    finally:
        if window:
            window.close()
        server.should_exit=True
        runner.join(5)
        listener.close()

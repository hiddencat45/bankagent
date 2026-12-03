"""Qt -> actual TCP -> Agent; progress is observed before the gated model finishes."""
import socket
import threading
import time

import uvicorn
from bankagent.api.server import create_app
from test_query_loop import Scripted, call, answer


def test_native_progress_cancel_failure_and_retry(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.preview import PreviewWindow
    qt = QApplication.instance() or QApplication([])
    reached, release = threading.Event(), threading.Event()
    class Model(Scripted):
        def complete_tools(self,*args,**kwargs):
            if len(self.requests)==1:
                reached.set()
                assert release.wait(15)
            return super().complete_tools(*args,**kwargs)
    model = Model(call('get_balance',{},'a'), answer(),
                  RuntimeError('test provider unavailable'), call('get_balance',{},'b'), answer())
    app = create_app(demo=True,query_model=model,database_path=tmp_path/'live.sqlite3')
    server = uvicorn.Server(uvicorn.Config(app,log_level='error'))
    listener = socket.socket()
    listener.bind(('127.0.0.1',0))
    port = listener.getsockname()[1]
    runner = threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True)
    runner.start()
    window = None
    def wait(predicate):
        until = time.monotonic()+15
        while time.monotonic()<until:
            qt.processEvents()
            if predicate():
                return
            time.sleep(.01)
        assert predicate(), window.status.text() if window else 'server did not start'
    try:
        wait(lambda:server.started)
        window = PreviewWindow(f'http://127.0.0.1:{port}')
        window.resize(1280,900)
        window.show()
        wait(lambda:not window.busy and window.snapshot is not None)
        window.send('查询余额')
        progress = window.assistant_box.progress
        wait(lambda:reached.is_set() and any('查询账户余额 · 完成' in line for line in progress.steps.values()))
        assert window.busy and progress.stop.isEnabled()
        assert any('查询账户余额 · 完成' in line for line in progress.steps.values())
        progress.details_toggle.click()
        window.grab().save(str(tmp_path/'actual-progress.png'))
        progress.stop.click()
        wait(lambda:bool(next(iter(app.state.service.active_runs.values())).cancelled.is_set()))
        release.set()
        wait(lambda:not window.busy)
        assert '已停止本次查询' in '\n'.join(window.conversation.transcript)
        assert not window.pending
        window.send('再查一下余额')
        wait(lambda:not window.busy)
        assert progress.retry.isVisible()
        progress.retry.click()
        wait(lambda:not window.busy and '5,000.00' in '\n'.join(window.conversation.transcript))
        assert not progress.retry.isVisible()
        assert not window.pending
    finally:
        release.set()
        if window:
            window.close()
        server.should_exit=True
        runner.join(5)
        listener.close()

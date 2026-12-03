"""Qt -> actual TCP -> Agent; progress is observed before the gated model finishes."""
import socket
import threading
import time

import uvicorn
from bankagent.api.server import create_app
from test_query_loop import Scripted, call, answer


def test_newest_question_waits_for_real_cancel_then_sends_once(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.preview import PreviewWindow
    qt = QApplication.instance() or QApplication([])
    reached, release = threading.Event(), threading.Event()
    class Model(Scripted):
        def complete_tools(self, *args, **kwargs):
            if len(self.requests) == 1:
                reached.set()
                assert release.wait(15)
            return super().complete_tools(*args, **kwargs)
    model = Model(call('get_balance', {}, 'old'), answer('旧回答不应显示'),
                  call('get_balance', {}, 'new'), answer('按最新问题查询完成'))
    application = create_app(demo=True, query_model=model, database_path=tmp_path/'replace.sqlite3')
    server = uvicorn.Server(uvicorn.Config(application,log_level='error'))
    listener = socket.socket(); listener.bind(('127.0.0.1', 0))
    runner = threading.Thread(target=lambda:server.run(sockets=[listener]), daemon=True)
    runner.start()
    window = None
    def wait(predicate):
        deadline = time.monotonic()+15
        while time.monotonic()<deadline:
            qt.processEvents()
            if predicate(): return
            time.sleep(.01)
        assert predicate(), window.status.text() if window else 'server'
    try:
        wait(lambda:server.started)
        window = PreviewWindow(f'http://127.0.0.1:{listener.getsockname()[1]}'); window.show()
        wait(lambda:not window.busy and window.snapshot is not None)
        window.send('查询余额')
        wait(lambda:reached.is_set() and window._stream_identity is not None)
        assert window.busy and window.input.isEnabled() and window.submit.isEnabled()
        window.input.setText('改查第一个问题'); window.submit.click()
        window.send('请按最新问题再查余额')
        wait(lambda:bool(next(iter(application.state.service.active_runs.values())).cancelled.is_set()))
        assert len(model.requests) == 1  # Still waiting for actual termination, no concurrent request.
        release.set()
        wait(lambda:window.last_query == '请按最新问题再查余额' and not window.busy)
        text = window.conversation.toPlainText()
        assert '旧回答不应显示' not in text
        assert '改查第一个问题' not in text
        assert text.count('你：请按最新问题再查余额') == 1
        assert '按最新问题查询完成' in text
        assert len(model.requests) == 4 and not window.pending
    finally:
        release.set()
        if window: window.close()
        server.should_exit=True; runner.join(5); listener.close()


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
        # A worker transport error has no reliable terminal SSE frame: retain the
        # replacement as a draft rather than silently launching another request.
        last_query = window.last_query
        window._replacement_question = '断线后先别自动发这个问题'
        window.receive('error', '连接中断，未收到终态')
        wait(lambda:window._replacement_question is None)
        assert window.input.text() == '断线后先别自动发这个问题'
        assert window.last_query == last_query and window.blocked
    finally:
        release.set()
        if window:
            window.close()
        server.should_exit=True
        runner.join(5)
        listener.close()

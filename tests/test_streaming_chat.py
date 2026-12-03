"""Answer text reaches native chat before the provider and HTTP run finish."""
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from bankagent.agent.model_providers import OpenAICompatibleModel, ProviderConfig
from bankagent.agent.wealth_qa import _model_points
from bankagent.api.server import create_app
from test_agent_streaming import sse
from test_query_loop import Scripted, call


@pytest.mark.parametrize('ending', ['success', 'failure', 'cancel'])
def test_provider_chunks_visible_in_chat_before_end(tmp_path, monkeypatch, ending):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.preview import PreviewWindow
    qt = QApplication.instance() or QApplication([])
    next_point, finish = threading.Event(), threading.Event()
    first = '账户余额为5000.00元。'
    second = '这是当前账户的查询结果。'

    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield sse({'tool_calls': [{'index': 0, 'id': 'explain', 'function': {
                'name': 'answer_with_evidence', 'arguments': '{"points":[' +
                json.dumps({'text': first, 'refs': ['C1']}, ensure_ascii=False)}}]})
            assert next_point.wait(15)
            if ending == 'failure':
                raise httpx.ReadError('test disconnected')
            yield sse({'tool_calls': [{'index': 0, 'function': {'arguments': ',' +
                json.dumps({'text': second, 'refs': ['C1']}, ensure_ascii=False)}}]})
            assert finish.wait(15)
            yield sse({'tool_calls': [{'index': 0, 'function': {'arguments': ']}'}}]}, 'tool_calls')
            yield b'data: [DONE]\n\n'

    provider = OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=Chunks(),
            headers={'Content-Type': 'text/event-stream'})))

    class Model(Scripted):
        def complete_tools(self, *args, **kwargs):
            if not self.requests:
                return super().complete_tools(*args, **kwargs)
            points = _model_points(provider, '解释余额', '当前账户', {'C1': first + second})
            if not points:
                raise RuntimeError('provider failed')
            return {'role': 'assistant', 'content': '\n'.join(points)}

    application = create_app(demo=True, query_model=Model(call('get_balance', {})),
                             database_path=tmp_path/'stream.sqlite3')
    server = uvicorn.Server(uvicorn.Config(application, log_level='error'))
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    runner = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    runner.start()
    window = None

    def wait(predicate):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            qt.processEvents()
            if predicate():
                return
            time.sleep(.01)
        assert predicate(), window.status.text() if window else 'server not ready'

    try:
        wait(lambda: server.started)
        window = PreviewWindow(f'http://127.0.0.1:{listener.getsockname()[1]}')
        window.resize(1040, 720)
        window.show()
        wait(lambda: not window.busy and window.snapshot is not None)
        window.send('查询余额')
        chat = window.conversation
        wait(lambda: first in chat.toPlainText() and chat.live_reply is not None
             and chat.live_reply['label'].isVisible())
        live = chat.live_reply
        assert window.busy and live and live['label'].isVisible()
        assert not next_point.is_set() and not finish.is_set()
        assert '回答尚未完成' in chat.toPlainText() and second not in chat.toPlainText()
        assert all(first not in line for line in chat.transcript)
        window.grab().save(str(tmp_path/'first-chunk.png'))
        bubble = live['body'].parentWidget()
        if ending == 'cancel':
            window.assistant_box.progress.stop.click()
            wait(lambda: next(iter(application.state.service.active_runs.values())).cancelled.is_set())
        next_point.set()
        if ending == 'success':
            wait(lambda: second in chat.toPlainText())
            assert window.busy and chat.live_reply['body'].parentWidget() is bubble
            assert chat.horizontalScrollBar().maximum() == 0
            window.grab().save(str(tmp_path/'second-chunk.png'))
        finish.set()
        wait(lambda: not window.busy)
        assert chat.live_reply is None and '回答尚未完成' not in chat.toPlainText()
        assert any(item is bubble for _, item in chat.rows)
        if ending == 'success':
            assert chat.toPlainText().count(first) == 1 and chat.toPlainText().count(second) == 1
            assert bubble.objectName() == 'assistantBubble'
        else:
            assert first not in chat.toPlainText()
            assert '已停止本次查询' in chat.toPlainText() if ending == 'cancel' else bubble.objectName() == 'errorBubble'
        window.grab().save(str(tmp_path/'finished.png'))
    finally:
        next_point.set()
        finish.set()
        if window:
            window.close()
        server.should_exit = True
        runner.join(5)
        listener.close()
        provider.close()


def test_chat_stream_replaces_segments_and_clear_resets_account(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.chat import ChatView
    qt = QApplication.instance() or QApplication([])
    chat = ChatView()
    chat.show()
    try:
        chat.add_message('user', '解释条款')
        chat.stream_frame('message', {'stream_phase': 'preview', 'text': '先到的核验句子'})
        chat.stream_frame('message', {'stream_phase': 'segment', 'text': '完整回复第一段'})
        assert '先到的核验句子' in chat.toPlainText()
        assert '完整回复第一段' not in chat.toPlainText()
        label = chat.live_reply['label']
        chat.add_turn([('message',{'text':'完整回复第一段','stream_phase':'final'}),
                       ('done', {'status':'COMPLETED'})], lambda _: '')
        assert label.text() == '完整回复第一段'
        assert chat.toPlainText().count('完整回复第一段') == 1
        chat.stream_frame('message', {'stream_phase':'preview','text':'尚未完成的新回答'})
        chat.add_turn([('done', {'status': 'AWAITING_CONFIRMATION'})], lambda _: '')
        assert chat.live_reply is None and len(chat.rows) == 2
        assert '尚未完成的新回答' not in chat.toPlainText()
        chat.stream_frame('message', {'stream_phase': 'preview', 'text': '旧账户内容'})
        chat.clear()
        assert not chat.rows and not chat.toPlainText() and chat.live_reply is None
    finally:
        chat.close()
        chat.deleteLater()
        qt.processEvents()

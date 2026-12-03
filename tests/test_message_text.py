"""Useful reply typography without rendering model-supplied HTML or resources."""
import pytest


@pytest.fixture
def label(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication,QLabel
    app = QApplication.instance() or QApplication([])
    widget = QLabel()
    yield widget
    widget.deleteLater(); app.processEvents()


def test_assistant_headings_emphasis_and_lists_keep_plain_accessible_source(label):
    from desktop.message_text import set_reply_text
    source = '## 花在哪里\n主要是**住宿**。\n- 退款已扣除\n- 转账单列'
    set_reply_text(label,source)
    assert '<b>住宿</b>' in label.text() and '• 退款已扣除' in label.text()
    assert label.accessibleDescription() == source
    assert '**住宿**' not in label.text() and '## 花在哪里' not in label.text()


def test_markup_is_escaped_and_plain_stream_reuses_the_label(label):
    from desktop.message_text import set_reply_text
    from PySide6.QtCore import Qt
    set_reply_text(label,'正在查找')
    assert label.textFormat() == Qt.TextFormat.PlainText and label.text() == '正在查找'
    source = '**依据** <img src="file:///private.png"> [打开](https://example.com)'
    set_reply_text(label,source)
    assert '<img' not in label.text() and '<a ' not in label.text()
    assert '&lt;img' in label.text() and label.accessibleDescription() == source


def test_user_question_does_not_wrap_into_a_tiny_column(label):
    from desktop.chat import ChatView
    from desktop.assistant_theme import STYLE
    from PySide6.QtWidgets import QApplication
    view = ChatView(); view.setStyleSheet(STYLE); view.resize(880,600); view.show()
    try:
        view.add_message('user','先只告诉我这份账单总共净消费多少，不用画图。')
        for _ in range(5):QApplication.processEvents()
        assert view.rows[0][1].width() >= 320
        assert view.rows[0][1].width() < view.viewport().width()
    finally:
        view.close(); view.deleteLater(); QApplication.processEvents()

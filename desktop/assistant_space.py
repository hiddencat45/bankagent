"""Overlay conversation space composed from the existing controller's widgets."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                              QPlainTextEdit, QScrollArea, QFrame)
from desktop.icons import icon


class MessageInput(QPlainTextEdit):
    returnPressed = Signal()
    filesDropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAccessibleName('业务请求')
        self.setPlaceholderText('问一笔消费、一项费用，或拖入账单…')
        self.setFixedHeight(92)
        self.composing = False

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and all(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if paths:
                self.filesDropped.emit(paths)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def text(self):
        return self.toPlainText()

    def setText(self, value):
        self.setPlainText(value)

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if self.composing and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.returnPressed.emit()
        else:
            super().keyPressEvent(event)


class AssistantSpace(QFrame):
    def __init__(self, owner):
        super().__init__(owner.centralWidget())
        self.owner = owner
        self.setObjectName('assistantSpace')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 14, 20, 14)
        header = QHBoxLayout()
        self.context = QLabel(); self.context.setObjectName('muted')
        self.context.setWordWrap(True)
        header.addStretch(1)
        for button in (owner.ai_expand, owner.ai_close):
            button.setObjectName('quietAction'); header.addWidget(button)
        outer.addLayout(header)
        center_row = QHBoxLayout(); center_row.addStretch()
        self.center = QWidget(); self.center.setObjectName('conversationCenter'); self.center.setMaximumWidth(880)
        self.column = QVBoxLayout(self.center); self.column.setContentsMargins(0, 0, 0, 0); self.column.setSpacing(14)
        self.top_space = QWidget(); self.column.addWidget(self.top_space, 1)
        self.welcome = QWidget(); welcome = QVBoxLayout(self.welcome)
        title = QLabel('我的财务'); title.setObjectName('welcomeTitle'); title.setAlignment(Qt.AlignmentFlag.AlignLeft)
        welcome.addWidget(title); self.column.addWidget(self.welcome)
        self.dataset_hint = QPushButton('还没有导入账单')
        self.dataset_hint.setObjectName('datasetHint')
        self.dataset_hint.clicked.connect(lambda: owner.open_statements())
        self.dataset_hint.hide()
        welcome.addWidget(self.dataset_hint,0,Qt.AlignmentFlag.AlignLeft)
        self.column.addWidget(owner.conversation, 1)
        from desktop.agent_progress import AgentProgress
        self.progress = AgentProgress()
        self.progress.stop_requested.connect(owner.stop_query)
        self.progress.retry_requested.connect(owner.retry_query)
        self.column.addWidget(self.progress)
        self.confirm_scroll = QScrollArea(); self.confirm_scroll.setWidgetResizable(True)
        self.confirm_scroll.setMaximumHeight(270); self.confirm_scroll.setMinimumHeight(240)
        self.column.addWidget(self.confirm_scroll)
        self.shortcuts = QWidget(); shortcuts = QHBoxLayout(self.shortcuts)
        self.shortcut_buttons = []
        for kind, label, prompt in [('ledger', '分析我的账单', '查看导入账单'),
                              ('overview', '最近钱花在哪', '最近钱花在哪里了'),
                              ('card', '比较理财产品', '帮我推荐理财产品')]:
            button = QPushButton(label); button.setObjectName('suggestion')
            button.setIcon(icon(kind))
            button.clicked.connect(lambda checked=False, value=prompt: self.prefill(value))
            shortcuts.addWidget(button); self.shortcut_buttons.append(button)
        shortcuts.addStretch()
        composer = QFrame(); composer.setObjectName('composer'); compose = QVBoxLayout(composer)
        compose.setContentsMargins(12, 8, 12, 8)
        compose.setSpacing(2)
        self.attachment_row = QWidget()
        self.attachment_layout = QHBoxLayout(self.attachment_row)
        self.attachment_layout.setContentsMargins(8, 4, 8, 0)
        self.attachment_name = QLabel()
        self.remove_attachment = QPushButton('×')
        self.remove_attachment.setAccessibleName('移除附件')
        self.remove_attachment.setObjectName('quietAction')
        self.attachment_layout.addWidget(self.attachment_name)
        self.attachment_layout.addStretch()
        self.attachment_layout.addWidget(self.remove_attachment)
        self.attachment_row.hide()
        compose.addWidget(self.attachment_row)
        compose.addWidget(owner.input)
        self.attachment_notice = QLabel('文件先在本机解析；在线分析仅发送必要的脱敏摘要与相关明细。')
        self.attachment_notice.setObjectName('muted')
        self.attachment_notice.setWordWrap(True)
        self.attachment_notice.hide()
        compose.addWidget(self.attachment_notice)
        self.diagnostics = QPushButton('处理过程'); self.diagnostics.setObjectName('quietAction'); self.diagnostics.setCheckable(True)
        self.diagnostics.toggled.connect(self.progress.details_toggle.setChecked)
        self.diagnostics.toggled.connect(lambda _:self.sync())
        footer = QHBoxLayout()
        self.import_statements = QPushButton('＋')
        self.import_statements.setAccessibleName('添加附件')
        self.import_statements.setObjectName('quietAction')
        self.import_statements.setToolTip('添加微信/支付宝 CSV、XLSX 或标准 JSON，与问题一起发送')
        footer.addWidget(self.import_statements)
        owner.input.setToolTip('Enter 发送，Shift+Enter 换行')
        self.diagnostics.hide()
        footer.addWidget(self.context); footer.addStretch(); footer.addWidget(self.diagnostics); footer.addWidget(owner.submit); compose.addLayout(footer)
        self.column.addWidget(composer)
        self.column.addWidget(self.shortcuts)
        self.feedback = QLabel(); self.feedback.setObjectName('muted'); self.feedback.setWordWrap(True)
        self.column.addWidget(self.feedback)
        self.bottom_space = QWidget(); self.column.addWidget(self.bottom_space, 1)
        self.column.addWidget(owner.history); owner.history.setMaximumHeight(100); owner.history.hide()
        center_row.addWidget(self.center, 1); center_row.addStretch(); outer.addLayout(center_row, 1)
        self.hide()

    def prefill(self, value):
        if self.owner.input.isEnabled():
            self.owner.input.setText(value); self.owner.input.setFocus()

    def sync(self):
        owner = self.owner
        self.progress.setVisible(bool(self.progress.summary.text()) and owner.pending is None and
                                 (owner.busy or self.diagnostics.isChecked() or self.progress.retry.isVisible()))
        self.diagnostics.setVisible(bool(self.progress.steps) and not owner.busy)
        self.column.setSpacing(8 if owner.pending else 14)
        active = bool(owner.conversation.rows) or owner.pending is not None
        for widget in (self.welcome, self.shortcuts, self.top_space, self.bottom_space):
            widget.setVisible(not active)
        owner.conversation.setVisible(active)
        self.confirm_scroll.setVisible(owner.pending is not None and self.isVisible())
        owner.confirm_actions.setVisible(owner.pending is not None)
        owner.conversation.setMinimumHeight(40 if owner.pending else 140)
        owner.input.setFixedHeight(48 if owner.pending else 58 if active else 92)
        mode = '在线 Agent' if owner.mode == '真实模型' else '离线演示 · 有限规则' if owner.mode == '离线规则' else owner.mode
        self.context.setText('离线演示' if owner.mode == '离线规则' else '')
        self.dataset_hint.setVisible(not active and bool(self.dataset_hint.property('hasRecords')))
        self.feedback.setText(('' if self.progress.isVisible() else '正在处理，请稍候…') if owner.busy else
                              '结果待核对，请使用原操作的核对按钮。' if owner.uncertain else
                              '' if owner.pending else
                              '请求未完成，请查看提示或重新连接。' if owner.blocked else '')
        self.feedback.setVisible(bool(self.feedback.text()))
        for button in self.shortcut_buttons:
            button.setEnabled(owner.input.isEnabled())
        self.import_statements.setEnabled(owner.input.isEnabled() and owner.pending is None)
        self.remove_attachment.setEnabled(not owner.busy)

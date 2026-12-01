"""Real request lifecycle and provisional text, separated from final receipts."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel


class AgentProgress(QWidget):
    stop_requested = Signal()
    retry_requested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        self.summary = QLabel()
        self.details_toggle = QPushButton('处理步骤')
        self.details_toggle.setCheckable(True)
        self.stop = QPushButton('停止查询')
        self.retry = QPushButton('重试查询')
        for button in (self.details_toggle, self.stop, self.retry):
            button.setObjectName('quietAction')
        actions.addWidget(self.summary, 1)
        for button in (self.details_toggle, self.stop, self.retry):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.text = QLabel()
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setWordWrap(True)
        self.text.setMaximumHeight(180)
        layout.addWidget(self.details)
        layout.addWidget(self.text)
        self.details_toggle.toggled.connect(self.details.setVisible)
        self.stop.clicked.connect(self.stop_requested)
        self.retry.clicked.connect(self.retry_requested)
        self.steps = {}
        self.reset()

    def reset(self):
        self.steps = {}
        self.text.clear()
        self.summary.clear()
        self.details.clear()
        self.details.hide()
        self.details_toggle.setChecked(False)
        self.stop.hide()
        self.retry.hide()
        self.hide()

    def begin(self):
        self.reset()
        self.summary.setText('正在连接查询服务…')
        self.stop.setEnabled(False)
        self.show()

    def frame(self, event, data):
        if event == 'status' and data.get('step') == 'started':
            self.summary.setText('请求已接收，正在处理')
            self.stop.setVisible(data.get('cancellable') is True)
            self.stop.setEnabled(data.get('cancellable') is True)
        if event == 'status' and isinstance(data.get('activity'), dict):
            item = data['activity']
            phases = {'started':'进行中','completed':'完成','failed':'失败','stopped':'已停止'}
            if item.get('phase') not in phases or not isinstance(item.get('label'), str):
                return
            line = item['label'][:80] + ' · ' + phases[item['phase']]
            if type(item.get('elapsed_ms')) is int:
                line += f"（{item['elapsed_ms']/1000:.1f}秒）"
            self.steps[item.get('id')] = line
            self.summary.setText(line)
            self.details.setText('\n'.join(self.steps.values()))
        if event == 'message' and data.get('stream_phase') in {'preview','segment'}:
            self.text.setText((self.text.text()+'\n'+data['text']).strip()[-4000:])
        if event == 'message' and data.get('stream_phase') == 'final':
            self.text.clear()
        if event == 'done':
            self.text.clear()
            self.stop.hide()
            self.summary.setText('查询已停止' if data['status'] == 'REJECTED' else
                                 '查询未完成' if data['status'] == 'FAILED' else '本轮处理结束')
            self.retry.setVisible(data['status'] == 'FAILED')

    def failed(self):
        self.stop.hide()
        self.text.clear()
        self.summary.setText('连接中断，本轮结果未完整接收')
        self.retry.show()

    def stopping(self):
        self.stop.setEnabled(False)
        self.summary.setText('正在停止，等待后端结束本次查询…')

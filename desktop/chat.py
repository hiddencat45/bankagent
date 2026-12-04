"""Native chat bubbles and receipt cards; no business execution or model parsing."""

import re
from html import escape

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QPixmap, QPainter, QColor
from PySide6.QtWidgets import (QScrollArea, QWidget, QVBoxLayout, QHBoxLayout,
                              QLabel, QPushButton, QSizePolicy, QLayout, QProgressBar)
from desktop.client import money
from desktop.contract_reader import local_contract_button
from desktop.icons import icon as native_icon
from desktop.message_text import set_reply_text
from desktop.wealth_chat import STYLE as WEALTH_CHAT_STYLE, render as render_wealth


def presented_receipts(receipts):
    """The last tool is the answer's evidence; earlier reads remain inspectable."""
    if not receipts:
        return []
    has_query = any(r['operation'] == 'STATEMENT_QUERY' for r in receipts)
    kept = [r for r in receipts[:-1] if not (has_query and r['operation'] == 'STATEMENT_OVERVIEW')]
    if receipts[-1]['operation'].startswith('STATEMENT_'):
        return [(receipts[-1],False)] + [(r,r['operation'].startswith('STATEMENT_')) for r in kept]
    return [(r,False) for r in [*kept,receipts[-1]]]


class ChatView(QScrollArea):
    receipt_opened = Signal(dict)
    wealth_opened = Signal(str, dict)
    reply_requested = Signal(str)
    statement_opened = Signal(dict)
    statement_correction_requested = Signal(dict)
    statement_query_requested = Signal(dict)
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName('与来财的对话')
        self.setMinimumHeight(140)
        self.content = QWidget()
        self.setWidget(self.content)
        self.stack = QVBoxLayout(self.content)
        self.stack.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.stack.setContentsMargins(4, 8, 4, 8)
        self.stack.setSpacing(14)
        self.stack.addStretch()
        self.rows = []
        self.transcript = []
        self.entries = []
        self.live_reply = None
        self.reply_body = None
        self.stream_timer = QTimer(self)
        self.stream_timer.setSingleShot(True)
        self.stream_timer.setInterval(30)
        self.stream_timer.timeout.connect(self.flush_stream)
        self.statement_version = 0
        self.placeholder = QLabel('可问余额、查询交易，或描述要办理的业务。\n写操作仍需明确确认。')
        self.placeholder.setWordWrap(True)
        self.stack.insertWidget(0, self.placeholder)
        self.setStyleSheet('''
            QScrollArea {border:0;background:transparent;}
            QWidget#userBubble {background:#dceee4;border:1px solid #c6dfd1;border-radius:12px;}
            QWidget#assistantBubble,QWidget#statementReport {background:#fffefb;border:1px solid #ced8ca;border-radius:14px;}
            QWidget#statementReport QLabel#assistantText,QWidget#statementReport QLabel#streamReply {font-size:21px;font-weight:600;}
            QWidget#statementReport QLabel#statementMetric {font-size:40px;font-weight:700;color:#223c2b;}
            QWidget#statementReport QLabel#metricCaption {font-size:16px;color:#516153;}
            QPushButton#statementRows,QPushButton#reportLink,QPushButton#statementFullAnalysis {font-size:15px;font-weight:600;}
            QWidget#receiptCard {background:#f7fcf9;border:1px solid #bdd9cb;border-radius:12px;}
            QWidget#errorBubble {background:#fff3ee;border:1px solid #e7c0b5;border-radius:12px;}
            QLabel {background:transparent;border:0;}
            QLabel#speaker {font-size:14px;color:#53634f;}
            QLabel#receiptAmount {font-size:24px;font-weight:600;color:#194f42;}
            QPushButton {background:#f6f8f3;color:#354e3e;border:1px solid #b8c8b9;border-radius:8px;padding:8px 12px;}
            QPushButton:hover {background:#e8f0e5;border-color:#78927c;}
            QPushButton:pressed,QPushButton:checked {background:#dce9d9;border-color:#4f7458;}
            QPushButton:focus {border:2px solid #4f7458;}
            QPushButton:disabled {background:#f1f2ef;color:#858d84;border-color:#d9ded6;}
            QPushButton#confirmStatementCategory {background:#315f45;color:white;border:1px solid #315f45;}
            QPushButton#confirmStatementCategory:hover {background:#244c35;}
            QPushButton#confirmStatementCategory:disabled {background:#f1f2ef;color:#858d84;border-color:#d9ded6;}
            QPushButton#statementFollowup {background:#edf3ee;border:0;border-radius:13px;color:#345b4c;padding:5px 12px;font-size:13px;}
            QPushButton#reportLink,QPushButton#statementFullAnalysis {background:transparent;border:0;color:#416b5c;padding:7px;}
            QPushButton#statementFollowup:hover,QPushButton#reportLink:hover,QPushButton#statementFullAnalysis:hover {background:#dcebe0;}
            QPushButton#statementFollowup:focus,QPushButton#reportLink:focus,QPushButton#statementFullAnalysis:focus {border:1px solid #50785e;}
            QPushButton#replyDetails {border:0;background:transparent;text-align:left;
                color:#60786c;padding:4px 0;font-size:12px;}
        ''' + WEALTH_CHAT_STYLE)
        self.follow_tail = True
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(lambda value: setattr(self, 'follow_tail', value >= bar.maximum()-24))
        bar.rangeChanged.connect(self.scroll_range_changed)

    def scroll_range_changed(self, low, high):
        if self.follow_tail:
            self.verticalScrollBar().setValue(high)

    @staticmethod
    def label(value, name=None):
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        if name:
            label.setObjectName(name)
        return label

    def reply_label(self, value):
        label = self.label('', 'assistantText')
        set_reply_text(label,value)
        return label

    def bubble(self, role, style, display_name=None):
        self.placeholder.hide()
        row = QWidget()
        row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        bubble = QWidget()
        bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        bubble.setObjectName(style)
        body = QVBoxLayout(bubble)
        body.setContentsMargins(20, 15, 20, 16)
        body.setSpacing(9)
        body.setAlignment(Qt.AlignmentFlag.AlignTop)
        speaker = self.label((display_name or '你') if role == 'user' else '来财', 'speaker')
        if role == 'user':
            speaker.setAlignment(Qt.AlignmentFlag.AlignRight)
        body.addWidget(speaker)
        if role == 'user':
            line.addStretch(1)
        else:
            speaker.setStyleSheet('font-size:17px;font-weight:600;color:#285943;padding-left:28px;')
            brand = QLabel(speaker)
            brand.setStyleSheet('padding:0;border:0;background:transparent;')
            brand.setPixmap(native_icon('brand',22).pixmap(22,22))
            brand.setGeometry(0,0,24,24)
        line.addWidget(bubble, 0, Qt.AlignmentFlag.AlignTop)
        if role == 'user':
            avatar = QLabel()
            avatar.setObjectName('userAvatar')
            avatar.setAccessibleName('用户头像')
            avatar.setFixedSize(28, 28)
            icon = QPixmap(56, 56)
            icon.fill(Qt.GlobalColor.transparent)
            painter = QPainter(icon)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#d2e7dc'))
            painter.drawEllipse(0, 0, 56, 56)
            painter.setBrush(QColor('#39715c'))
            painter.drawEllipse(20, 11, 16, 16)
            painter.drawRoundedRect(13, 30, 30, 18, 9, 9)
            painter.end()
            icon.setDevicePixelRatio(2)
            avatar.setPixmap(icon)
            line.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        else:
            line.addStretch(1)
        self.stack.insertWidget(self.stack.count() - 1, row)
        self.rows.append((row, bubble))
        if not getattr(self, 'restoring', False):
            from desktop.motion import fade_in
            fade_in(row)
        QTimer.singleShot(0, self.fit_bubbles)
        return body

    def fit_bubbles(self):
        for _, bubble in self.rows:
            width = max(120, int(self.viewport().width() * (.70 if bubble.objectName() == 'userBubble' else .94)) - 16)
            bubble.setMinimumHeight(0)
            bubble.setMaximumWidth(width)
            # Wrapped QLabel size hints otherwise collapse a long reply into a narrow column.
            if bubble.objectName() == 'userBubble':
                label = bubble.layout().itemAt(1).widget()
                ideal = max((label.fontMetrics().horizontalAdvance(line) for line in label.text().split('\n')),default=120)+42
                bubble.setMinimumWidth(min(width,max(120,ideal)))
            else:
                bubble.setMinimumWidth(width if bubble.objectName()=='statementReport' else min(width,660 if bubble.objectName()=='assistantBubble' else 480))
            bubble.layout().invalidate()
            bubble.setMinimumHeight(max(bubble.minimumSizeHint().height(),
                                        bubble.layout().totalHeightForWidth(bubble.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_bubbles()

    def stream_frame(self, event, data):
        if event != 'message' or data.get('stream_phase') not in {'preview', 'segment'}:
            return
        phase = data['stream_phase']
        if self.live_reply is None:
            body = self.bubble('assistant', 'assistantBubble')
            label = self.label('', 'streamReply')
            body.addWidget(label)
            self.live_reply = {'body': body, 'label': label, 'phase': phase, 'text': ''}
            body.itemAt(0).widget().setText('来财')
        live = self.live_reply
        # Backend segments describe the complete reply, not extra model points.
        if live['phase'] != phase:
            if live['phase'] == 'preview' and phase == 'segment':
                return  # Final backend segments duplicate the model preview; final will reconcile once.
            live.update(phase=phase, text='')
        live['text'] += ('\n\n' if phase == 'segment' and live['text'] else '') + data['text']
        if not self.stream_timer.isActive():
            self.stream_timer.start()

    def flush_stream(self):
        if self.live_reply is None:
            return
        live = self.live_reply
        set_reply_text(live['label'],live['text'])
        self.fit_bubbles()
        QTimer.singleShot(0, self.fit_bubbles)

    def discard_stream(self):
        self.stream_timer.stop()
        if self.live_reply is None:
            return
        bubble = self.live_reply['body'].parentWidget()
        row = next(row for row, item in self.rows if item is bubble)
        self.rows.remove((row, bubble))
        self.stack.removeWidget(row)
        row.hide()
        row.deleteLater()
        self.live_reply = None

    def add_message(self, role, value, error=False, display_name=None, date_replies=(), thread=None):
        if not value:
            return
        reused_label = None
        for button in self.findChildren(QPushButton,'wealthQuickReply'):button.setEnabled(False)
        style = 'errorBubble' if error else 'userBubble' if role == 'user' else 'assistantBubble'
        if role == 'assistant' and self.live_reply is not None:
            body = self.live_reply['body']
            self.stream_timer.stop()
            if not error and '\n条款依据 · ' not in value:
                reused_label = self.live_reply['label']
            self.live_reply = None
            while reused_label is None and body.count() > 1:
                widget = body.takeAt(1).widget()
                widget.hide()
                widget.deleteLater()
            body.itemAt(0).widget().setText('来财')
            bubble = body.parentWidget()
            bubble.setObjectName(style)
            bubble.style().unpolish(bubble)
            bubble.style().polish(bubble)
            QTimer.singleShot(0, self.fit_bubbles)
        else:
            body = self.bubble(role, style, display_name)
        self.reply_body = body if role == 'assistant' else None
        visible, _, source = value.rpartition('\n')
        if role == 'assistant' and '\n条款依据 · ' in visible and source.startswith('https://'):
            from bankagent.banking.wealth_contracts import CONTRACTS
            allowed = {doc['source'] for doc in CONTRACTS.values()}
            if source in allowed:
                before, separator, peer = visible.rpartition('\n对照原文　')
                links = [('C', source, '打开这款产品的官方条款')]
                if separator and peer in allowed:
                    visible = before
                    links.append(('P', peer, '打开对照产品的官方条款'))
                main, marker, evidence = visible.partition('\n条款依据 · ')
                body.addWidget(self.reply_label(main))
                body.addWidget(self.label('条款依据 · ' + evidence.split('\n',1)[0], 'speaker'))
                details = QWidget(); details.setObjectName('wealthEvidence')
                detail_body = QVBoxLayout(details); detail_body.setContentsMargins(0,8,0,0)
                detail_body.addWidget(self.reply_label(evidence.split('\n',1)[1] if '\n' in evidence else ''))
                toggle = QPushButton('查看条款依据'); toggle.setCheckable(True)
                toggle.setObjectName('wealthEvidenceToggle'); toggle.setCursor(Qt.CursorShape.PointingHandCursor)
                toggle.toggled.connect(details.setVisible)
                toggle.toggled.connect(lambda checked: toggle.setText('收起条款依据' if checked else '查看条款依据'))
                toggle.toggled.connect(self.fit_bubbles)
                body.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft); body.addWidget(details); details.hide()
                for prefix, url, label in links:
                    page = re.search(r'^\[' + prefix + r'\d+\] 第\s*(\d+)(?:\s*[、,，–—－~至到-]\s*\d+)*\s*页', visible, re.MULTILINE)
                    target = url + '#page=' + page[1] if page and url.lower().endswith('.pdf') else url
                    link = QLabel('<a href="' + escape(target, quote=True) + '">' + label + ' ↗</a>')
                    link.setOpenExternalLinks(True)
                    detail_body.addWidget(link)
                    codes = [code for code, doc in CONTRACTS.items() if doc['source']==url]
                    if len(codes)==1:
                        locator = '第'+page[1]+'页' if page else ''
                        section = '条款依据' if prefix=='C' else '对照条款'
                        version = re.search('^'+section+r' · [^\n]*?(\d{4}-\d{2}-\d{2})\s*$',visible,re.MULTILINE)
                        detail_body.addWidget(local_contract_button(codes[0],url,locator,
                                       '查看本地合同' if prefix=='C' else '查看对照产品本地合同',
                                       version=version[1] if version else None))
            else:
                body.addWidget(self.reply_label(value))
        elif reused_label is not None:
            set_reply_text(reused_label,value)
        else:
            body.addWidget(self.reply_label(value) if role == 'assistant' else self.label(value))
        if role=='assistant' and not error:
            from bankagent.agent.wealth_interview import quick_replies
            for reply in date_replies or quick_replies(value):
                button=QPushButton(reply);button.setObjectName('wealthQuickReply')
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                if date_replies:
                    button.setProperty('recommendationThread', thread)
                    button.clicked.connect(lambda checked=False,text=reply:self.wealth_opened.emit(
                        'adjust', {'choice':text, 'thread':thread}))
                else:
                    button.clicked.connect(lambda checked=False,text=reply:self.reply_requested.emit(text))
                body.addWidget(button)
        self.transcript.append(('你：' if role == 'user' else '来财：') + value)
        self.entries.append(('message', role, value, display_name, tuple(date_replies), thread))

    def add_receipt(self, receipt, summary, thread=None, intermediate=False):
        from copy import deepcopy
        self.entries.append(('receipt', deepcopy(receipt), summary, thread) + ((True,) if intermediate else ()))
        from desktop.statements import render as render_statement
        target = self.reply_body
        if intermediate:
            body = self.bubble('assistant','statementEvidence')
            data = receipt.get('data') or {}
            toggle = QPushButton('查看前一步查询依据'+(f" · 匹配 {data['count']} 笔" if 'count' in data else ''))
            toggle.setObjectName('previousStatementEvidence')
            toggle.setCheckable(True)
            content = QWidget(); content.setObjectName('statementIntermediateContent')
            target = QVBoxLayout(content); target.setContentsMargins(0,0,0,0)
            body.addWidget(toggle); body.addWidget(content); content.hide()
            toggle.toggled.connect(content.setVisible)
            toggle.toggled.connect(self.fit_bubbles)
            body.parentWidget().setProperty('statementVersion',data.get('dataset_version',self.statement_version))
        statement = render_statement(self, receipt, body=target)
        if statement is not None:
            self.mark_statement_version((receipt.get('data') or {}).get('dataset_version', self.statement_version))
            self.transcript.append(summary)
            return statement
        if thread and receipt['operation'] == 'RECOMMEND_WEALTH' and receipt['status'] == 'COMPLETED':
            for button in self.findChildren(QPushButton):
                if button.property('recommendationThread') == thread:
                    button.setEnabled(False)
        wealth = render_wealth(self, receipt, thread, body=target)
        if wealth is not None:
            self.transcript.append(summary)
            return wealth
        body = target if target is not None else self.bubble('assistant', 'receiptCard' if receipt['status'] == 'COMPLETED' else 'errorBubble')
        if receipt['operation'] == 'GET_BALANCE' and receipt['status'] == 'COMPLETED':
            body.addWidget(self.label('账户余额'))
            body.addWidget(self.label('¥ ' + money(receipt['data']['balance_minor']), 'receiptAmount'))
        else:
            body.addWidget(self.label(summary))
        data = receipt.get('data') or {}
        from bankagent.banking.wealth import OPERATIONS
        if receipt['operation'] in OPERATIONS:
            button = QPushButton('查看理财并核对 →')
            button.setObjectName('wealthChatLink')
            button.clicked.connect(lambda: self.receipt_opened.emit(receipt))
            body.addWidget(button)
        if receipt['operation'] == 'QUERY_BILLS' and receipt['status'] == 'COMPLETED':
            categories = {}
            for row in data.get('transactions', []):
                if row['kind'] == 'EXPENSE':
                    categories[row['category']] = categories.get(row['category'], 0) + row['amount_minor']
            for category, amount in sorted(categories.items(), key=lambda item: -item[1]):
                body.addWidget(self.label(category + '  ¥ ' + money(amount)))
                bar = QProgressBar(); bar.setRange(0, 1000); bar.setValue(amount*1000//max(1, sum(categories.values())))
                bar.setTextVisible(False); bar.setFixedHeight(5); body.addWidget(bar)
        if receipt['status'] == 'COMPLETED' and receipt['operation'] in {
                'QUERY_BILLS', 'TRANSFER', 'BATCH_TRANSFER', 'PAY_BY_CARD', 'QUERY_CARD_LIMITS',
                'ACTIVATE_DEBIT_CARD', 'FREEZE_CARD', 'UNFREEZE_CARD', 'ISSUE_DEBIT_CARD'}:
            button = QPushButton('查看相关交易  →' if receipt['operation'] in {
                'QUERY_BILLS', 'TRANSFER', 'BATCH_TRANSFER', 'PAY_BY_CARD'} else '查看卡片与可用操作  →')
            button.setObjectName('quietAction')
            button.clicked.connect(lambda: self.receipt_opened.emit(receipt))
            body.addWidget(button)
        self.transcript.append(summary)
        return body

    def add_turn(self, events, summarize, pending=False):
        # Explanations stay visible; source receipts follow as supporting evidence.
        from bankagent.banking.wealth import OPERATIONS
        wealth_result = any(event == 'card' and data.get('type') == 'result'
                            and data['payload']['operation'] in OPERATIONS
                            and data['payload']['status'] == 'COMPLETED' for event, data in events)
        wealth_summaries = {summarize(data['payload']) for event, data in events
                           if event == 'card' and data.get('type') == 'result'
                           and data['payload']['operation'] in OPERATIONS
                           and data['payload']['status'] == 'COMPLETED'}
        for event, data in events:
            if event in {'message', 'error'}:
                value = data.get('text', data.get('message', ''))
                # This fixed transport notice duplicates the structured receipt below.
                if event == 'message' and wealth_result and (value in wealth_summaries or value == (
                        '已读取模拟业务结果，具体金额、筛选理由和订单状态见下方服务端回执。'
                        '理财申请已提交不等于成交或到账；未核实真实渠道的在售和到账信息。')):
                    continue
                self.add_message('assistant', value, error=event == 'error',
                                 date_replies=data.get('date_replies', ()), thread=data.get('thread_id'))
        self.discard_stream()
        receipts = [data['payload'] for event,data in events if event=='card' and data.get('type')=='result']
        thread = next((data['thread_id'] for _,data in events if data.get('thread_id')),None)
        for receipt,intermediate in presented_receipts(receipts):
            self.add_receipt(receipt,summarize(receipt),thread,intermediate)

    def mark_statement_version(self, version):
        self.statement_version = max(self.statement_version, version)
        for _, bubble in self.rows:
            old = bubble.property('statementVersion')
            note = bubble.findChild(QLabel, 'statementDatasetState')
            if note is not None:
                note.setText('账单依据已变化；这是历史分析，请重新查询。' if old < self.statement_version else '')
                note.setVisible(old < self.statement_version)
                if old < self.statement_version:
                    for button in bubble.findChildren(QPushButton, 'confirmStatementCategory'):
                        button.setEnabled(False)

    def clear(self):
        for row, _ in self.rows:
            self.stack.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows.clear()
        self.live_reply = None
        self.reply_body = None
        self.transcript.clear()
        self.entries.clear()
        self.statement_version = 0
        self.follow_tail = True
        self.placeholder.show()

    def toPlainText(self):
        """Accessible transcript of visible messages and business receipts."""
        partial = ['来财（回答尚未完成）：' + self.live_reply['text']] if self.live_reply else []
        return '\n'.join([*self.transcript, *partial])

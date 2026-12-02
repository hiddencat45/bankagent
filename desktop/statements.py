"""Statement attachments and trusted charts, sharing the main conversation."""
import base64
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel,
                              QPushButton, QProgressBar, QTableWidget, QTableWidgetItem, QVBoxLayout)

from bankagent.banking.statement_analysis import summary
from bankagent.banking.statement_files import MAX_FILE_BYTES
from desktop.client import money as positive_money


def money(minor):
    return ('-' if minor < 0 else '') + positive_money(abs(minor))


def render(chat, receipt):
    if not receipt['operation'].startswith('STATEMENT_'):
        return None
    body = chat.bubble('assistant', 'statementReport')
    data = receipt.get('data') or {}
    if receipt['status'] != 'COMPLETED':
        body.addWidget(chat.label(data.get('message', '账单查询未完成，请重新查询。')))
        return body
    body.addWidget(chat.label(summary(data), 'statementSummary'))
    body.parentWidget().setProperty('statementVersion', data['dataset_version'])
    body.addWidget(chat.label(f"账单数据版本 {data['dataset_version']} · 金额由本地程序计算", 'speaker'))
    body.addWidget(chat.label('', 'statementDatasetState'))
    if data.get('needs_clarification'):
        return body
    if data.get('category_proposal'):
        proposal = data['category_proposal']
        row = data['subject']
        body.addWidget(chat.label(f"{row['occurred_at'][:16]} · ¥ {money(row['amount_minor'])} · 当前分类 {row['category']}"))
        button = QPushButton('确认分类')
        button.setObjectName('confirmStatementCategory')
        button.clicked.connect(lambda:chat.statement_correction_requested.emit(dict(proposal)))
        body.addWidget(button)
        body.addWidget(chat.label('确认后账单数据版本更新，旧分析会标为历史结果。', 'speaker'))
        return body
    if 'net_expense_minor' in data:
        body.addWidget(chat.label(f"净消费 ¥ {money(data['net_expense_minor'])}  ·  "
                                 f"流入 ¥ {money(data['inflow_minor'])}  ·  流出 ¥ {money(data['outflow_minor'])}"))
        largest = max((abs(r['amount_minor']) for r in data['by_category']), default=1) or 1
        for row in data['by_category']:
            body.addWidget(chat.label(row['category'] + '  ¥ '+money(row['amount_minor'])))
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(max(0, row['amount_minor'])*1000//largest)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            bar.setStyleSheet('QProgressBar {background:#efeeea;border:0;} QProgressBar::chunk {background:#789286;}')
            body.addWidget(bar)
        if data.get('unknown_location_count'):
            body.addWidget(chat.label(f"另有 {data['unknown_location_count']} 条缺少地点依据，未归入这个城市。"))
        if data.get('unlinked_refund_count'):
            body.addWidget(chat.label(f"{data['unlinked_refund_count']} 条退款尚未关联原消费，未从消费分类中扣减。"))
    rows = data.get('rows', [])
    if rows:
        table = QTableWidget(len(rows), 5)
        table.setHorizontalHeaderLabels(['日期', '商户/说明', '分类', '金额（元）', '分类与地点依据'])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i,row in enumerate(rows):
            for j,value in enumerate((row['occurred_at'][:10], row['merchant'] or row['description'], row['category'],
                                      money(row['amount_minor']), row['category_basis']+'；'+(row['location_basis'] or '地点待核实'))):
                table.setItem(i, j, QTableWidgetItem(value))
        table.resizeColumnsToContents()
        table.setMinimumHeight(160)
        table.setMaximumHeight(380)
        table.setVisible(False)
        button = QPushButton(f'查看本页 {len(rows)} 条明细与依据')
        button.setCheckable(True)
        button.toggled.connect(table.setVisible)
        button.toggled.connect(chat.fit_bubbles)
        body.addWidget(button)
        body.addWidget(table)
        if data.get('has_more'):
            body.addWidget(chat.label('还有更多记录，可以继续问下一页；汇总包含全部匹配记录。'))
    if 'filters' in data:
        detail = QPushButton('打开完整账单分析 →')
        detail.clicked.connect(lambda:chat.statement_opened.emit(data['filters']))
        body.addWidget(detail)
    return body


class ImportDialog(QDialog):
    def __init__(self, preview, parent):
        super().__init__(parent)
        self.preview = preview
        self.setWindowTitle('确认导入账单')
        self.resize(680, 380)
        layout = QVBoxLayout(self)
        source = {'wechat':'微信', 'alipay':'支付宝', 'standard':'标准账单'}.get(preview['source'], preview['source'])
        label = QLabel(f"{source} · {preview.get('start', '')} 至 {preview.get('end', '')}\n"
                       f"有效记录 {preview.get('records', preview['added'])} 条，已忽略 {preview.get('ignored',0)} 条未完成交易。\n"
                       f"预计新增 {preview['added']} 条，已有 {preview['skipped']} 条。")
        label.setWordWrap(True)
        layout.addWidget(label)
        self.choices = {}
        for item in preview.get('review', []):
            row = item['record']
            layout.addWidget(QLabel(row['occurred_at'][:10]+' '+row['merchant']+' '+money(row['amount_minor'])+' 元'))
            choice = QComboBox()
            choice.addItem('请核对：疑似同笔交易', 'unselected')
            choice.addItem('保留为另一笔交易', None)
            for existing in item['matches']:
                choice.addItem('与已有记录为同一笔：'+existing['occurred_at'][:10]+' '+existing['merchant'], existing['record_id'])
            self.choices[row['record_id']] = choice
            layout.addWidget(choice)
        self.error = QLabel()
        layout.addWidget(self.error)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        actions.button(QDialogButtonBox.StandardButton.Ok).setText('确认导入')
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        actions.accepted.connect(self.confirm)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def confirm(self):
        if any(c.currentData() == 'unselected' for c in self.choices.values()):
            self.error.setText('请核对疑似重复记录；日期金额相同也可能是两笔不同交易。')
            return
        self.accept()


class StatementController(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        owner.input.filesDropped.connect(self.open_files)
        owner.assistant_box.import_statements.clicked.connect(self.choose)
        self.preview = None

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self.owner, '导入微信或支付宝原始账单', '', '账单 (*.csv *.xlsx *.json)')
        self.open_files(paths)

    def open_files(self, paths):
        owner = self.owner
        if not paths:
            return
        if owner.busy or owner.pending or not owner.client.token:
            owner.status.setText('请先完成当前操作，再导入账单。')
            return
        if len(paths) != 1:
            owner.status.setText('请一次拖入一份账单；导入后可以继续追加其他渠道。')
            return
        path = Path(paths[0])
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError('账单文件大小不能超过 8 MB')
            payload = {'filename':path.name, 'content_base64':base64.b64encode(path.read_bytes()).decode()}
        except (OSError, ValueError):
            owner.status.setText('无法读取账单，请检查文件权限和大小（上限 8 MB）。')
            return
        owner.toggle_assistant(True)
        self.preview = None
        owner.status.setText('正在识别账单格式并核对记录…')
        owner.run('statement_preview', lambda: owner.client.statement_request('/preview', payload))

    def receive(self, kind, data):
        if not kind.startswith('statement_'):
            return False
        owner = self.owner
        owner.busy = False
        owner.controls()
        if kind == 'statement_preview' or data.get('review'):
            self.preview = {**(self.preview or {}), **data}
            dialog = ImportDialog(self.preview, owner)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                payload = {'preview_id':self.preview['preview_id'],
                           'decisions':{key:combo.currentData() for key,combo in dialog.choices.items()}}
                owner.run('statement_imported', lambda:owner.client.statement_request('/confirm', payload))
            else:
                owner.status.setText('已取消导入，原有账单保持不变。')
        elif kind == 'statement_imported':
            owner.conversation.add_message('assistant', f"已导入 {data['added']} 条记录，跳过 {data['skipped']} 条已有记录。"
                                           f"当前账单版本 {data['version']}。可以继续问分类、时间范围和明细。")
            owner.run('statement_report', lambda:owner.client.statement_request('/query', {}))
        elif kind == 'statement_report':
            receipt = {'operation':'STATEMENT_QUERY', 'status':'COMPLETED', 'data':data, 'error_code':None}
            owner.conversation.add_receipt(receipt, summary(data), owner.thread)
            owner.assistant_box.dataset_hint.setText(f"当前账单 · {data['count']} 条 · 版本 {data['dataset_version']}")
            owner.statement_page.data = None
            owner.status.setText('账单已更新 · '+('可继续自然语言追问' if owner.mode == '真实模型' else '离线演示，支持查看全部导入账单'))
            owner.assistant_box.sync()
        return True

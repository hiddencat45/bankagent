"""Statement attachments and trusted charts, sharing the main conversation."""
import base64
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel,
                              QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QVBoxLayout, QHBoxLayout)

from bankagent.banking.statement_analysis import summary
from bankagent.banking.statement_presentation import METRIC_LABELS, metric_is_present
from bankagent.banking.statement_files import MAX_FILE_BYTES
from desktop.client import money as positive_money
from desktop.charts import BarChart, TrendChart, amount


def money(minor):
    return ('-' if minor < 0 else '') + positive_money(abs(minor))


def presentation(data):
    view = data.get('view','auto')
    if view in {'summary','categories','trend','details'}:
        return view
    if 'rows' in data and 'net_expense_minor' not in data:
        return 'details'
    return 'categories' if len(data.get('by_category',[])) > 1 else 'summary'


def render(chat, receipt, body=None):
    if not receipt['operation'].startswith('STATEMENT_'):
        return None
    has_reply = (body is not None and any(body.parentWidget().findChildren(QLabel, name)
                    for name in ('assistantText','streamReply'))) or (
                    body is None and bool(chat.rows and chat.rows[-1][1].objectName() == 'assistantBubble'))
    if has_reply and body is None:
        bubble = chat.rows[-1][1]
        bubble.setObjectName('statementReport')
        body = bubble.layout()
    elif body is None:
        body = chat.bubble('assistant', 'statementReport')
    if body.parentWidget().objectName() == 'assistantBubble':
        body.parentWidget().setObjectName('statementReport')
    data = receipt.get('data') or {}
    if receipt['status'] != 'COMPLETED':
        body.addWidget(chat.label(data.get('message', '账单查询未完成，请重新查询。')))
        return body
    if 'net_expense_minor' not in data:
        body.addWidget(chat.label(summary(data), 'statementSummary'))
    scope = (chat.label(f"{data['start']} 至 {data['end']}  ·  {data['count']} 笔",'speaker')
             if 'net_expense_minor' in data else None)
    body.parentWidget().setProperty('statementVersion', data['dataset_version'])
    basis = chat.label(summary(data), 'speaker')
    basis.hide()
    evidence = QPushButton('数据依据')
    evidence.setObjectName('quietAction')
    evidence.setCheckable(True)
    evidence.toggled.connect(basis.setVisible)
    evidence.toggled.connect(chat.fit_bubbles)
    dataset_state = chat.label('', 'statementDatasetState')
    dataset_state.hide()
    body.addWidget(dataset_state)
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
        return body
    view = presentation(data)
    if 'net_expense_minor' in data and data['count']:
        answered = has_reply and any(metric_is_present(data,label.accessibleDescription())
            for label in body.parentWidget().findChildren(QLabel) if label.accessibleDescription())
        if view == 'categories' or (view == 'summary' and not answered):
            metric = data.get('metric','net_expense_minor') if view == 'summary' else 'net_expense_minor'
            caption = METRIC_LABELS[metric]
            if view == 'categories' and (data.get('filters') or {}).get('period') in ('本周','这周'):
                caption = '本周净消费'
            body.addWidget(chat.label(caption, 'metricCaption'))
            body.addWidget(chat.label('¥ '+money(data[metric]), 'statementMetric'))
        if scope:
            body.addWidget(scope)
        if view == 'categories' and data.get('by_category'):
            from desktop.statement_visuals import StatementVisuals
            charts = StatementVisuals(data, categories_only=True)
            charts.selected.connect(chat.statement_query_requested.emit)
            body.addWidget(charts)
        elif view == 'trend' and data.get('cash_trend'):
            chart = TrendChart()
            chart.set_data(data['cash_trend']['points'])
            body.addWidget(chart)
            body.addWidget(chat.label(f"每 {data['cash_trend']['bucket_days']} 天汇总 · 绿：流入 · 橙：流出（含资金转移）",'speaker'))
        if data.get('unknown_location_count'):
            body.addWidget(chat.label(f"另有 {data['unknown_location_count']} 条缺少地点依据，未归入这个城市。"))
        if data.get('unlinked_refund_count'):
            basis.setText(basis.text() + f"\n{data['unlinked_refund_count']} 笔退款待关联，暂未抵扣消费。")
    elif 'net_expense_minor' in data:
        body.addWidget(scope)
        body.addWidget(chat.label('当前范围没有匹配的记录，可以调整时间或筛选条件。'))
    actions = QHBoxLayout()
    actions.setContentsMargins(0, 0, 0, 0)
    body.addLayout(actions)
    rows = data.get('rows', [])
    if rows:
        table = QTableWidget(len(rows), 4)
        table.setHorizontalHeaderLabels(['日期', '商户/说明', '分类', '金额（元）'])
        table.verticalHeader().hide()
        table.setShowGrid(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i,row in enumerate(rows):
            for j,value in enumerate((row['occurred_at'][:10], row['merchant'] or row['description'], row['category'],
                                      {'IN':'+','OUT':'−','NEUTRAL':''}[row['direction']]+money(row['amount_minor']))):
                item = QTableWidgetItem(value)
                tooltip = row['merchant']+'\n'+row['description']+'\n'+row['category_basis']+'；'+(row['location_basis'] or '地点待核实')
                item.setToolTip('<qt>'+escape(tooltip).replace('\n','<br>')+'</qt>')
                if j == 3:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(i, j, item)
        table.resizeColumnsToContents()
        table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        table.setFixedHeight(min(280,45+table.verticalHeader().defaultSectionSize()*len(rows)))
        expanded = view == 'details' or data.get('expand_details', False)
        table.setVisible(expanded)
        coverage = f"{len(rows)} / {data['count']}" if data.get('has_more') else str(len(rows))
        button = QPushButton(f'查看明细 · {coverage}')
        button.setObjectName('statementRows')
        button.setCheckable(True)
        button.setChecked(expanded)
        button.toggled.connect(table.setVisible)
        button.toggled.connect(chat.fit_bubbles)
        actions.addWidget(button)
        body.addWidget(table)
        button.setToolTip('展开本页交易，汇总金额涵盖全部匹配记录')
    evidence.setObjectName('reportLink')
    actions.addWidget(evidence)
    actions.addStretch()
    body.addWidget(basis)
    if 'filters' in data:
        detail = QPushButton('完整分析 ↗')
        detail.setObjectName('statementFullAnalysis')
        detail.setAccessibleName('查看完整账单分析')
        detail.clicked.connect(lambda:chat.statement_opened.emit(data['filters']))
        actions.addWidget(detail)
        followups = []
        if any(row['category'] == '待确认' for row in data.get('by_category', [])):
            followups.append(('核对待分类交易', '看看这个范围里待确认分类的记录，先解释依据'))
        known = next((row['category'] for row in data.get('by_category', [])
                      if row['category'] != '待确认' and row['amount_minor'] > 0), None)
        if known and view == 'summary':
            followups.append((f'{known}明细', f'只看刚才范围里的{known}明细'))
        if data.get('has_more'):
            followups.append(('下一页明细', '继续看刚才查询的下一页明细'))
        suggestions = QHBoxLayout()
        suggestions.setSpacing(10)
        for caption, prompt in followups[:2]:
            button = QPushButton(caption + '  ↗')
            button.setToolTip(prompt)
            button.setObjectName('statementFollowup')
            # Bind the source card's scope, even if another query has since run.
            scope = {**data['filters'], 'start':data['start'], 'end':data['end']}
            if '下一页' in prompt:
                scope['offset'] = scope.get('offset', 0) + scope.get('limit', 30)
            else:
                scope['offset'] = 0
            conditions = [f"{scope['start']}至{scope['end']}"]
            for key, label in (('categories','分类'), ('exclude_categories','排除分类'),
                               ('merchant','商户'), ('city','有依据的地点'), ('keywords','相关词任一匹配')):
                if scope.get(key):
                    value = scope[key]
                    conditions.append(label+'：'+('、'.join(value) if isinstance(value, list) else value))
            if scope.get('amount_gt_minor') is not None:
                conditions.append('单笔大于'+money(scope['amount_gt_minor'])+'元')
            if '下一页' in prompt:
                conditions.append(f"从第{scope['offset']+1}条开始，每页{scope.get('limit',30)}条")
            question = '请重新查询导入账单，替换当前筛选为：'+'；'.join(conditions)+'。'+prompt
            button.clicked.connect(lambda checked=False, value=question: chat.reply_requested.emit(value))
            suggestions.addWidget(button)
        if followups:
            suggestions.addStretch()
            body.addLayout(suggestions)
    return body


class ImportDialog(QDialog):
    def __init__(self, preview, parent):
        super().__init__(parent)
        self.preview = preview
        self.setWindowTitle('确认导入账单')
        layout = QVBoxLayout(self)
        source = {'wechat':'微信', 'alipay':'支付宝', 'standard':'标准账单'}.get(preview['source'], preview['source'])
        label = QLabel(f"{source} · {preview.get('start', '')} 至 {preview.get('end', '')}\n"
                       f"有效记录 {preview.get('records', preview['added'])} 条，已忽略 {preview.get('ignored',0)} 条未完成交易。\n"
                       f"预计新增 {preview['added']} 条，已有 {preview['skipped']} 条。")
        label.setWordWrap(True)
        layout.addWidget(label)
        notice = QLabel('文件在本机解析。在线分析会使用必要的脱敏摘要与相关明细。')
        notice.setWordWrap(True);layout.addWidget(notice)
        if preview.get('unknown_category_count'):
            layout.addWidget(QLabel(f"{preview['unknown_category_count']} 笔分类待确认，可以先分析，稍后再核对。"))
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
        actions.button(QDialogButtonBox.StandardButton.Ok).setText('使用这份账单')
        actions.button(QDialogButtonBox.StandardButton.Ok).setObjectName('primary')
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        actions.button(QDialogButtonBox.StandardButton.Cancel).setObjectName('quietAction')
        actions.accepted.connect(self.confirm)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def confirm(self):
        if getattr(self, 'can_confirm', None) and not self.can_confirm():
            self.error.setText('请等待当前操作结束，再使用这份账单。')
            return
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
        self.path = None
        self.question = None
        self.review = None
        self.notice = None
        owner.assistant_box.remove_attachment.clicked.connect(self.clear)
        owner.conversation.statement_query_requested.connect(self.query_filters)

    def query_filters(self, filters):
        owner = self.owner
        if owner.busy or owner.pending or owner.uncertain or not owner.client.token:
            return
        owner.run('statement_report', lambda:{**owner.client.statement_request('/query',filters),'view':'categories','expand_details':True})

    def clear(self):
        self.path = None
        self.question = None
        self.preview = None
        self.notice = None
        if self.review is not None:
            self.review.hide()
            self.review.setEnabled(False)
            self.review = None
        self.owner.assistant_box.attachment_row.hide()


    def submit(self, question):
        owner = self.owner
        if owner.busy or owner.pending or self.path is None:
            return
        if self.review is not None:
            self.review.hide()
            self.review.setEnabled(False)
            self.review = None
        self.question = question.strip() or '分析导入账单'
        try:
            payload = {'filename':self.path.name,
                       'content_base64':base64.b64encode(self.path.read_bytes()).decode()}
        except OSError:
            owner.status.setText('附件已无法读取，请重新选择。')
            return
        owner.conversation.add_message('user', self.question+'\n附件：'+self.path.name)
        owner.input.clear()
        owner.assistant_box.attachment_row.hide()

        owner.status.setText('正在本机识别附件…')
        owner.assistant_box.progress.reset()
        owner.run('statement_preview', lambda: owner.client.statement_request('/preview', payload))

    def failed(self):
        if self.question:
            self.owner.input.setText(self.question)
            self.question = None
            self.owner.assistant_box.attachment_row.show()


    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self.owner, '添加附件', '', '账单 (*.csv *.xlsx *.json)')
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
            if path.suffix.lower() not in {'.csv', '.xlsx', '.json'}:
                raise ValueError('暂时支持微信/支付宝 CSV、XLSX 和标准 JSON。')
            if path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError('账单文件大小不能超过 8 MB')
        except OSError:
            owner.status.setText('无法读取附件，请检查文件权限。')
            return
        except ValueError as exc:
            owner.status.setText(str(exc))
            return
        owner.toggle_assistant(True)
        self.clear()
        self.path = path
        owner.assistant_box.attachment_name.setText('附件 · '+path.name)
        owner.assistant_box.attachment_row.show()
        owner.input.setFocus()

    def receive(self, kind, data):
        if not kind.startswith('statement_'):
            return False
        owner = self.owner
        owner.busy = False
        owner.controls()
        if kind == 'statement_preview' or data.get('review'):
            self.preview = {**(self.preview or {}), **data}
            body = owner.conversation.bubble('assistant', 'statementImport')
            dialog = ImportDialog(self.preview, owner)
            dialog.setParent(body.parentWidget())
            dialog.setWindowFlags(Qt.WindowType.Widget)
            body.addWidget(dialog)
            dialog.show()
            self.review = dialog
            dialog.can_confirm = lambda:not (owner.busy or owner.pending or owner.uncertain or owner.blocked)
            owner.status.setText('附件已识别，请核对后继续。')
            def confirm():
                if self.review is not dialog:
                    return
                if owner.busy or owner.pending or owner.uncertain or owner.blocked:
                    dialog.show()
                    return
                payload = {'preview_id':self.preview['preview_id'],
                           'decisions':{key:combo.currentData() for key,combo in dialog.choices.items()}}
                self.review = None
                dialog.setEnabled(False)
                dialog.hide()
                self.notice = QLabel('附件已确认，正在准备回答…')
                body.addWidget(self.notice)
                owner.run('statement_imported', lambda:owner.client.statement_request('/confirm', payload))
            def cancel():
                if self.review is not dialog:
                    return
                self.review = None
                owner.input.setText(self.question or '')
                self.question = None
                owner.assistant_box.attachment_row.show()

                body.addWidget(QLabel('此次未使用附件。'))
                owner.status.setText('已取消使用附件，账单未改变。可以修改问题或移除附件。')
            dialog.accepted.connect(confirm)
            dialog.rejected.connect(cancel)
            owner.assistant_box.sync()
            owner.conversation.fit_bubbles()
        elif kind == 'statement_imported':
            question = self.question
            if self.notice is not None:
                bubble = self.notice.parentWidget()
                chat = owner.conversation
                row = next((row for row, item in chat.rows if item is bubble), None)
                if row is not None:
                    chat.rows.remove((row, bubble))
                    chat.stack.removeWidget(row)
                    row.hide()
                    row.deleteLater()
            self.clear()
            owner.conversation.mark_statement_version(data['version'])
            owner.latest_statement_version = data['version']
            owner.statement_page.data = None
            owner.status.setText(f"附件已就绪 · 新增{data['added']}笔，已有{data['skipped']}笔")
            if question:
                owner.continue_attachment(question)
        elif kind == 'statement_report':
            receipt = {'operation':'STATEMENT_QUERY', 'status':'COMPLETED', 'data':data, 'error_code':None}
            owner.conversation.add_message('assistant', '筛选后的账单', thread=owner.thread)
            owner.conversation.add_receipt(receipt, summary(data), owner.thread)
            owner.assistant_box.dataset_hint.hide()
            owner.statement_page.data = None
            owner.status.setText('账单已更新 · '+('可继续自然语言追问' if owner.mode == '真实模型' else '离线演示，支持查看全部导入账单'))
            owner.assistant_box.sync()
        return True

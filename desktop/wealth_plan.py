"""Read-only presentation of the exact plan receipt, separate from bank profiles."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QComboBox, QTableWidget, QTableWidgetItem, QHeaderView, QTextBrowser
from html import escape
from desktop.statements import money


def condition_text(snapshot):
    if not snapshot:
        return '尚无方案'
    terms = snapshot['conditions']
    return (f"{terms.get('fund_purpose') or '未指定用途'} · 比较金额 {money(terms['budget_minor'])} 元 · "
            f"用钱日期 {terms.get('need_on') or '未指定'} · {terms.get('priority') or '综合比较'}")


class PlanPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.context = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        self.heading = QLabel('本次对话的资金计划')
        layout.addWidget(self.heading)
        self.version = QComboBox()
        self.version.currentIndexChanged.connect(self.refresh)
        layout.addWidget(self.version)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['产品份额', '比较结论', '优先名次', '实际条款及筛选依据'])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((190, 100, 75)):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setFixedHeight(250)
        layout.addWidget(self.table)
        self.evidence = QTextBrowser()
        self.evidence.setOpenExternalLinks(True)
        self.evidence.setFixedHeight(125)
        self.evidence.setPlaceholderText('选择产品查看完整理由与条款来源。')
        layout.addWidget(self.evidence)
        self.table.itemSelectionChanged.connect(self.show_evidence)
        self.hide()

    def set_context(self, context):
        self.context = context
        self.version.blockSignals(True)
        self.version.clear()
        for key, name in (('current', '当前已确认方案'), ('trial', '临时试算（尚未采用）'), ('previous', '上一已确认方案')):
            if context.get(key):
                self.version.addItem(name, key)
        selected = context.get('view') or ('trial' if context['mode'] == 'trial' else 'current')
        self.version.setCurrentIndex(max(0, self.version.findData(selected)))
        self.version.blockSignals(False)
        self.show()
        self.refresh()

    def refresh(self):
        if not self.context or not self.version.currentData():
            return
        from bankagent.banking.wealth import PRODUCT_BY_CODE
        context = self.context
        snapshot = context[self.version.currentData()]
        self.heading.setText('资金计划 ' + context['plan_id'] + ' · 对话比较结果')
        explanation = condition_text(snapshot) + f"\n计算基准日 {snapshot.get('computed_on') or '待核对'}；条款快照与历史方案不会被账户刷新覆盖。"
        if cash := snapshot.get('statement_reference'):
            explanation += f"\n现金流参考：{cash['start']} 至 {cash['end']}，版本 {cash['dataset_version']}。比较金额由用户确认。"
        if context.get('trial'):
            explanation += '\n临时试算不改变当前方案；在对话中明确采用后才替换。'
        self.summary.setText(explanation)
        rows = sorted(snapshot['products'], key=lambda r: (r.get('recommendation_rank') or 999, r['product_code']))
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            code = row['product_code']
            status = {'matched':'符合条件', 'excluded':'不符合条件', 'review':'待核实'}.get(row.get('match_status'), '待核实')
            evidence = '；'.join(row.get('reasons') or [])
            evidence += '\n' + row.get('channel', '') + ' · ' + row.get('version', '')
            for j, value in enumerate((PRODUCT_BY_CODE.get(code, {}).get('short_name', code)+'\n'+code,
                                       status, row.get('recommendation_rank') or '—', evidence)):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                self.table.setItem(i, j, item)
            self.table.setRowHeight(i, 100)
        self.rows = rows
        if rows:self.table.selectRow(0)
        self.show_evidence()

    def show_evidence(self):
        index = self.table.currentRow()
        rows = getattr(self, 'rows', [])
        if not 0<=index<len(rows):return
        row = rows[index]
        text = '<br>'.join(escape(reason) for reason in row.get('reasons', []))
        source = row.get('source', '')
        if source.startswith('https://'):
            text += '<br><a href="'+escape(source, quote=True)+'">'+escape(row.get('channel', '')+' · '+row.get('version', '')+' · 官方条款原文')+'</a>'
        self.evidence.setHtml(text)

    def clear(self):
        self.context = None
        self.table.setRowCount(0)
        self.evidence.clear()
        self.hide()

"""Import everyday cash flows and hand a confirmed budget to recommendations."""
import csv
import json
import re
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from desktop.client import money


def read_statement(path):
    source = Path(path)
    if source.stat().st_size > 2_000_000:
        raise ValueError('账单文件大小上限为 2 MB。')
    with source.open(encoding='utf-8-sig', newline='') as stream:
        if source.suffix.lower() == '.json':
            snapshot = json.load(stream)
            if not isinstance(snapshot, dict):
                raise ValueError('JSON 账单须包含 currency 和 rows。')
            return snapshot
        if source.suffix.lower() != '.csv':
            raise ValueError('请选择 CSV 或 JSON 文件。')
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)) or not {'日期','摘要','金额'}.issubset(fields):
            raise ValueError('CSV 首行须包含「日期、摘要、金额」三列，列名须唯一。')
        rows = []
        for record in reader:
            line = reader.line_num
            if None in record or any(record[k] is None for k in fields):
                raise ValueError(f'第 {line} 行列数与表头不一致。')
            amount = record['金额'].strip()
            if not re.fullmatch(r'[+-]?[0-9]{1,9}(?:\.[0-9]{1,2})?', amount):
                raise ValueError(f'第 {line} 行的金额请用元填写，支出为负、入账为正，最多两位小数。')
            row = {'id':record.get('流水号','').strip() or f'CSV-{line}', 'date':record['日期'].strip(),
                   'label':record['摘要'].strip(), 'amount_minor':int(Decimal(amount)*100)}
            if not record.get('流水号','').strip():
                row['generated_id'] = True
            if related := record.get('关联流水号','').strip():
                row['original_id'] = related
            rows.append(row)
        if not 1 <= len(rows) <= 1000:
            raise ValueError('每份账单可导入 1 至 1000 笔流水。')
        explicit = {r['id'] for r in rows if not r.get('generated_id')}
        reserved = explicit | {r.get('original_id') for r in rows}
        for row in rows:
            if row.get('generated_id') and row['id'] in explicit:
                token = 'local-' + row['id']
                while token in reserved:
                    token = '_' + token
                row['id'] = token
                reserved.add(token)
        return {'currency':'CNY', 'rows':rows}


class TravelDialog(QDialog):
    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.report = None
        self.confirmed_minor = None
        self.setWindowTitle('导入与核对账单')
        self.resize(790, 510)
        layout = QVBoxLayout(self)
        self.open_file = QPushButton('选择账单文件（CSV / JSON）')
        self.open_file.clicked.connect(self.choose_file)
        layout.addWidget(self.open_file)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['日期', '摘要', '支出（元）', '入账（元）'])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        guide = QLabel('CSV 只需日期、摘要、金额三列。支出填负数，入账填正数。导入会保留已有流水；无流水号且疑似重复时，请逐笔核对。')
        guide.setWordWrap(True)
        layout.insertWidget(1, guide)
        self.summary = QLabel('请选择账单文件。')
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.budget_toggle = QPushButton('用账单估算理财预算')
        self.budget_toggle.setCheckable(True)
        self.budget_toggle.setAutoDefault(False)
        layout.addWidget(self.budget_toggle)
        self.budget_panel = QWidget()
        form = QFormLayout(self.budget_panel)
        self.opening = QDoubleSpinBox()
        self.budget = QDoubleSpinBox()
        for field in (self.opening, self.budget):
            field.setRange(0, 100000000)
            field.setDecimals(2)
            field.setSuffix(' 元')
        form.addRow('期初可支配金额', self.opening)
        form.addRow('本次用于理财', self.budget)
        self.limit = QLabel()
        form.addRow('本期收支后可用预算', self.limit)
        layout.addWidget(self.budget_panel)
        self.budget_panel.hide()
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        actions = QDialogButtonBox()
        self.done_button = actions.addButton('完成', QDialogButtonBox.ButtonRole.AcceptRole)
        self.done_button.setObjectName('primary')
        self.done_button.setDefault(True)
        self.done_button.clicked.connect(self.accept)
        self.open_file.setAutoDefault(False)
        self.confirm = actions.addButton('确认预算并选理财', QDialogButtonBox.ButtonRole.ActionRole)
        self.confirm.setAutoDefault(False)
        self.confirm.hide()
        self.budget_toggle.toggled.connect(self.budget_panel.setVisible)
        self.budget_toggle.toggled.connect(self.confirm.setVisible)
        self.budget_toggle.toggled.connect(self.update_button)
        self.confirm.clicked.connect(self.confirm_budget)
        layout.addWidget(actions)
        self.opening.valueChanged.connect(self.update_limit)
        self.manual_budget = 0
        self.budget.valueChanged.connect(self.select_budget)
        self.update_limit()
        try:
            existing = client.travel()
            if existing:
                self.display(existing)
        except (OSError, ValueError):
            self.error.setText('暂时无法读取本账户的账单。')

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择账单文件', str(Path(__file__).resolve().parents[1]/'examples'), '账单 (*.csv *.json)')
        if path:
            self.import_file(path)

    def import_file(self, path):
        try:
            snapshot = read_statement(path)
            choices = {}
            result = self.client.import_statement(snapshot, choices)
            corrections = {}
            while 'review' in result or 'corrections' in result:
                if 'review' in result:
                    decision = self.review_matches(result['review'])
                    if decision is not None:
                        choices.update(decision)
                else:
                    decision = self.review_corrections(result['corrections'])
                    if decision is not None:
                        corrections.update(decision)
                if decision is None:
                    self.error.setText('已取消本次导入。')
                    return
                result = (self.client.import_statement(snapshot, choices, corrections) if corrections
                          else self.client.import_statement(snapshot, choices))
            old_start = min(r['date'] for r in self.report['entries']) if self.report else None
            self.display(result['report'])
            notice = f"本次新增 {result['added']} 笔，已有 {result['skipped']} 笔。"
            if result.get('corrected'):
                notice += f"已更正 {result['corrected']} 笔。"
            if old_start and min(r['date'] for r in self.report['entries']) < old_start:
                self.opening.setValue(0)
                self.budget.setValue(0)
                self.manual_budget = 0
                if self.budget_toggle.isChecked():
                    notice += '账期起点已提前，请重新核对期初可支配金额和本次预算。'
            self.error.setText(notice)
        except (ValueError, OSError, csv.Error) as exc:
            self.error.setText('导入失败，仍显示上一次成功导入的结果。' + (str(exc) if isinstance(exc, ValueError) else '请检查文件和本地连接。'))

    def review_corrections(self, rows):
        def describe(values):
            kind, original = values
            return f'{kind or "未分类"}，关联流水 {original or "无"}'
        lines = [f"{r['label']}（{r['id']}）　{describe(r['before'])} → {describe(r['after'])}" for r in rows]
        dialog = QMessageBox(self)
        dialog.setWindowTitle('核对历史流水更正')
        dialog.setText('请核对分类和关联流水，再确认本次导入。')
        dialog.setDetailedText('\n'.join(lines))
        dialog.setInformativeText('\n'.join(lines[:5]) + ('\n其余更正请展开详情。' if len(lines) > 5 else ''))
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        dialog.button(QMessageBox.StandardButton.Ok).setText('确认更正并导入')
        dialog.button(QMessageBox.StandardButton.Cancel).setText('取消导入')
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if dialog.exec() == QMessageBox.StandardButton.Ok:
            return {r['id']:r['token'] for r in rows}
        return None

    def review_matches(self, rows):
        dialog = QDialog(self)
        dialog.setWindowTitle('核对疑似重复流水')
        dialog.resize(750, 420)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('日期、摘要和金额相同。请选择对应的历史流水，或将其记为另一笔。'))
        table = QTableWidget(len(rows), 4)
        table.setHorizontalHeaderLabels(['日期', '摘要', '金额（元）', '本次处理'])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(table)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText('取消导入')
        save = actions.addButton('确认并导入', QDialogButtonBox.ButtonRole.AcceptRole)
        save.setEnabled(False)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        pickers = {}
        for i, row in enumerate(rows):
            signed = ('−' if row['amount_minor']<0 else '+') + money(abs(row['amount_minor']))
            for j, value in enumerate((row['date'],row['label'],signed)):
                table.setItem(i,j,QTableWidgetItem(value))
            picker = QComboBox()
            picker.addItem('请选择')
            for match in row['matches']:
                picker.addItem('已入账 · ' + match,match)
            picker.addItem('另一笔，新增')
            pickers[row['id']] = picker
            table.setCellWidget(i,3,picker)
            picker.currentIndexChanged.connect(lambda:save.setEnabled(all(p.currentIndex()>0 for p in pickers.values())))
        layout.addWidget(actions)
        if dialog.exec():
            return {key:p.currentData() for key,p in pickers.items()}
        return None

    def display(self, report):
        self.report = report
        self.table.setRowCount(len(report['entries']))
        for index, row in enumerate(report['entries']):
            amount = row['amount_minor']
            values = [row['date'], row['label'], money(-amount) if amount < 0 else '—',
                      money(amount) if amount > 0 else '—']
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip('流水号 ' + row['id'] + (f" · 关联原流水 {row['original_id']}" if row['original_id'] else ''))
                self.table.setItem(index, column, item)
        change = report['change_minor']
        direction = '净流入' if change >= 0 else '净流出'
        dates = [r['date'] for r in report['entries']]
        self.summary.setText(f"{min(dates)} 至 {max(dates)}　共 {len(dates)} 笔　入账 {money(report['inflow_minor'])} 元　支出 {money(report['outflow_minor'])} 元　{direction} {money(abs(change))} 元")
        self.update_limit()
        if report.get('future_count'):
            self.summary.setText(self.summary.text() + f"。截至 {report['as_of']}，当日预算已排除 {report['future_count']} 笔未来流水。")

    def select_budget(self, value):
        self.manual_budget = value
        self.update_button()

    def update_limit(self):
        opening_minor = int(Decimal(str(self.opening.value())) * 100)
        available = max(0, opening_minor + self.report.get('available_change_minor', self.report['change_minor'])) if self.report else 0
        self.limit.setText(money(available) + ' 元')
        self.budget.blockSignals(True)
        self.budget.setMaximum(min(available, 10**10) / 100)
        self.budget.setValue(min(self.manual_budget, self.budget.maximum()))
        self.budget.blockSignals(False)
        self.update_button()

    def update_button(self):
        self.confirm.setEnabled(self.budget_toggle.isChecked() and bool(self.report) and self.budget.value() > 0)

    def confirm_budget(self):
        if self.confirm.isEnabled():
            self.confirmed_minor = int(Decimal(str(self.budget.value())) * 100)
            self.accept()

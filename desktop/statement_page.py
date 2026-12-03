"""Personal-statement workspace; all queries and corrections use the shared API."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QMessageBox, QInputDialog, QCheckBox, QScrollArea, QLayout)
from bankagent.banking.statements import CATEGORIES
from desktop.statements import money
from desktop.analysis_views import StatementCharts


def label(value, name=None):
    item = QLabel(value)
    item.setWordWrap(True)
    item.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        item.setObjectName(name)
    return item


class StatementPage(QWidget):
    requested = Signal(dict)
    correction_requested = Signal(dict)
    deletion_requested = Signal(str)
    clear_requested = Signal()
    import_requested = Signal()
    ask_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.data = None
        self.overview = None
        self.filters = {'period':'全部', 'limit':50}
        self.offset = 0
        self.allowed = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll)
        layout = QVBoxLayout(self.content)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(8,12,8,12)
        layout.setSpacing(16)
        header = QHBoxLayout()
        header.addWidget(label('账单分析','title'))
        header.addStretch()
        self.import_button = QPushButton('导入账单')
        self.import_button.setObjectName('primary')
        self.import_button.clicked.connect(self.import_requested.emit)
        self.ask = QPushButton('带着筛选去问来财')
        self.ask.clicked.connect(self.ask_about)
        header.addWidget(self.ask)
        header.addWidget(self.import_button)
        layout.addLayout(header)
        self.coverage = label('还没有导入账单。支持微信、支付宝 CSV / XLSX 和项目标准 JSON。','muted')
        layout.addWidget(self.coverage)
        filters = QHBoxLayout()
        self.period = QComboBox()
        for name in ('全部','本月','上月','近30天'):
            self.period.addItem(name,name)
        self.period.addItem('沿用对话的日期范围',None)
        self.category = QComboBox()
        self.category.addItem('全部分类',None)
        for name in CATEGORIES:
            self.category.addItem(name,name)
        self.merchant = QLineEdit()
        self.merchant.setPlaceholderText('按商户或商品说明查找')
        self.apply = QPushButton('应用筛选')
        self.apply.clicked.connect(self.apply_filters)
        self.merchant.returnPressed.connect(self.apply_filters)
        self.reset = QPushButton('重置')
        self.reset.clicked.connect(self.reset_filters)
        for w in (self.period,self.category,self.merchant,self.apply,self.reset):
            filters.addWidget(w)
        layout.addLayout(filters)
        self.scope = label('导入后即可看分类构成、收支和逐笔依据。','muted')
        layout.addWidget(self.scope)
        stats = QHBoxLayout()
        self.metrics = {}
        for key,title in (('net_expense_minor','净消费'),('inflow_minor','记录流入'),('outflow_minor','记录流出')):
            group = QVBoxLayout()
            group.addWidget(label(title,'muted'))
            value = label('—','statementMetric')
            self.metrics[key] = value
            group.addWidget(value)
            stats.addLayout(group)
        layout.addLayout(stats)
        self.plan_button = QPushButton('用这段现金流辅助准备理财计划')
        self.plan_button.setToolTip('只带入当前账单范围作为参考，比较金额仍由你确认。')
        self.plan_button.clicked.connect(lambda:self.ask_about(for_plan=True))
        layout.addWidget(self.plan_button, 0, Qt.AlignmentFlag.AlignLeft)
        content = QHBoxLayout()
        self.chart = StatementCharts()
        self.chart.setMinimumWidth(280)
        self.chart.setMaximumWidth(420)
        content.addWidget(self.chart,2)
        self.table = QTableWidget(0,6)
        self.table.setObjectName('statementTable')
        self.table.setHorizontalHeaderLabels(['日期','商户 / 商品','分类','收支','金额（元）','分类与地点依据'])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5,QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.itemSelectionChanged.connect(self.sync_controls)
        self.table.setMinimumHeight(220)
        content.addWidget(self.table,4)
        layout.addLayout(content,1)
        self.note = label('仅涵盖已导入的数据，不能据此确定完整资产或可投资金额。','muted')
        layout.addWidget(self.note)
        actions = QHBoxLayout()
        self.correct = QPushButton('纠正所选分类')
        self.correct.clicked.connect(self.correct_selected)
        self.previous = QPushButton('上一页')
        self.previous.clicked.connect(lambda:self.turn(-1))
        self.next = QPushButton('下一页')
        self.next.clicked.connect(lambda:self.turn(1))
        self.pagination = label('尚无记录','muted')
        actions.addWidget(self.correct)
        actions.addStretch()
        for w in (self.pagination,self.previous,self.next):
            actions.addWidget(w)
        layout.addLayout(actions)
        batches = QHBoxLayout()
        self.batches = QComboBox()
        self.batches.setMinimumWidth(220)
        self.delete = QPushButton('删除所选导入批次')
        self.delete.clicked.connect(self.delete_selected)
        batches.addWidget(self.batches,1)
        batches.addWidget(self.delete)
        self.clear_all = QPushButton('清空账单')
        self.clear_all.setObjectName('quietAction')
        self.clear_all.clicked.connect(self.confirm_clear)
        batches.addWidget(self.clear_all)
        layout.addLayout(batches)
        self.sync_controls()

    def clear(self, message=None):
        self.data = self.overview = None
        self.filters = {'period':'全部','limit':50}
        self.offset = 0
        self.period.setCurrentIndex(0)
        self.category.setCurrentIndex(0)
        self.merchant.clear()
        self.table.setRowCount(0)
        self.batches.clear()
        self.clear_chart()
        for value in self.metrics.values():
            value.setText('—')
        self.coverage.setText(message or '还没有导入账单。拖入原始文件，或点击右上角导入。')
        self.scope.setText('当前没有可展示的分析。')
        self.pagination.setText('尚无记录')
        self.sync_controls()

    def clear_chart(self):
        self.chart.set_data({})

    def show_data(self, payload):
        self.overview, data = payload['overview'], payload['analysis']
        self.data = data
        self.filters = dict(data.get('filters',self.filters))
        self.offset = self.filters.get('offset',0)
        info = self.overview
        self.coverage.setText(f"当前数据集 · {info['count']} 条 · 版本 {info['dataset_version']} · "
                             +(f"{info['start']} 至 {info['end']}" if info['count'] else '尚无导入记录'))
        scope = (data['question'] if data.get('needs_clarification') else
                 f"本次范围：{data['start']} 至 {data['end']} · {data['count']} 条；日期包含两端。")
        self.scope.setText(scope)
        conditions = []
        for key,title in (('categories','分类'),('exclude_categories','排除分类'),('city','地点'),('merchant','商户')):
            value = self.filters.get(key)
            if value:
                conditions.append(title+'：'+('、'.join(value) if isinstance(value,list) else value))
        if self.filters.get('amount_gt_minor') is not None:
            conditions.append('单笔金额 > '+money(self.filters['amount_gt_minor'])+' 元')
        if conditions:
            self.scope.setText(scope+'\n'+'；'.join(conditions))
        self.period.setCurrentIndex(self.period.count()-1 if self.filters.get('start') else
                                    max(0,self.period.findData(self.filters.get('period','全部'))))
        selected_categories = self.filters.get('categories') or []
        self.category.setCurrentIndex(max(0,self.category.findData(selected_categories[0] if len(selected_categories)==1 else None)))
        self.merchant.setText(self.filters.get('merchant') or '')
        self.chart.set_data(data)
        for key,value in self.metrics.items():
            value.setText('¥ '+money(data[key]) if key in data else '—')
        rows = data.get('rows',[])
        self.table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            basis = row['category_basis']+'；'+(row['location_basis'] or '地点未确定')
            values = (row['occurred_at'][:10],row['merchant'] or row['description'],row['category'],
                      {'IN':'流入','OUT':'流出','NEUTRAL':'不计收支'}[row['direction']],money(row['amount_minor']),basis)
            for j,value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(i,j,item)
        self.pagination.setText(f"{self.offset+1 if rows else 0}—{self.offset+len(rows)} / {data.get('count',0)} 条")
        self.note.setText(data.get('scope_note','地点不足，请在对话中补充行程范围。')+
                          (f"另有 {data['unlinked_refund_count']} 条退款待核实。" if data.get('unlinked_refund_count') else ''))
        self.batches.clear()
        for batch in info.get('imports',[]):
            source = {'wechat':'微信','alipay':'支付宝','standard':'标准账单'}[batch['source']]
            self.batches.addItem(f"{source} · {batch['start']}—{batch['end']} · {batch['count']} 条",batch['id'])
        self.sync_controls()

    def set_available(self, allowed):
        self.allowed = allowed
        self.sync_controls()

    def sync_controls(self):
        for widget in (self.import_button,self.apply,self.reset,self.period,self.category,self.merchant):
            widget.setEnabled(self.allowed)
        has_data = bool(self.data and self.overview and self.overview['count'])
        self.ask.setEnabled(self.allowed and has_data)
        self.plan_button.setEnabled(self.allowed and has_data)
        self.correct.setEnabled(self.allowed and self.table.currentRow() >= 0)
        self.delete.setEnabled(self.allowed and self.batches.count() > 0)
        self.clear_all.setEnabled(self.allowed)
        self.previous.setEnabled(self.allowed and has_data and self.offset > 0)
        self.next.setEnabled(self.allowed and has_data and bool(self.data.get('has_more')))

    def apply_filters(self):
        filters = dict(self.filters)
        if self.period.currentData() is not None:
            filters.pop('start',None)
            filters.pop('end',None)
            filters['period'] = self.period.currentData()
        filters.update(categories=[self.category.currentData()] if self.category.currentData() else None,
                       merchant=self.merchant.text().strip() or None,offset=0)
        self.requested.emit(filters)

    def reset_filters(self):
        self.requested.emit({'period':'全部','limit':50})

    def turn(self, delta):
        self.requested.emit({**self.filters,'offset':max(0,self.offset+delta*self.filters.get('limit',50))})

    def ask_about(self, checked=False, *, for_plan=False):
        if not self.data:
            return
        conditions = []
        if self.data.get('start'):
            conditions.append(f"{self.data['start']} 至 {self.data['end']}")
        for field,prefix in (('categories','分类'),('exclude_categories','排除分类'),('city','地点'),('merchant','商户'),('keywords','相关词任一匹配')):
            value = self.filters.get(field)
            if value:
                conditions.append(prefix+'：'+('、'.join(value) if isinstance(value,list) else value))
        if self.filters.get('amount_gt_minor') is not None:
            conditions.append('单笔金额大于'+money(self.filters['amount_gt_minor'])+'元')
        ending = ('。然后按这段范围提供现金流参考，辅助准备一笔理财计划；先让我确认比较金额，不要把净流入当作可投资额。'
                  if for_plan else '，并解释明细依据。')
        self.ask_requested.emit('请分析已导入账单，'+('；'.join(conditions) if conditions else '全部记录')+ending)

    def correct_selected(self):
        if not self.allowed or not self.data or self.table.currentRow() < 0:
            return
        row = self.data['rows'][self.table.currentRow()]
        category,accepted = QInputDialog.getItem(self,'纠正分类','将所选记录归为：',CATEGORIES,
                                               CATEGORIES.index(row['category']),False)
        if not accepted:
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle('保存分类')
        dialog.setText(f"将 {row['merchant']} 归为「{category}」。原始平台分类会保留。")
        once = dialog.addButton('只改这一笔',QMessageBox.ButtonRole.AcceptRole)
        future = dialog.addButton('相同商户也这样分类',QMessageBox.ButtonRole.ActionRole)
        expense = None
        if row['kind'] == 'TRANSFER':
            future.setEnabled(False)
            if row['direction'] == 'OUT':
                expense = QCheckBox('这笔转账实际用于消费，计入消费统计')
                expense.setChecked(row.get('expense_confirmed',False))
                dialog.setCheckBox(expense)
        dialog.addButton('取消',QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() in (once,future):
            correction = {'record_id':row['record_id'],'category':category,'merchant_rule':dialog.clickedButton() is future}
            if expense is not None:
                correction['as_expense'] = expense.isChecked()
            self.correction_requested.emit(correction)

    def delete_selected(self):
        if not self.allowed or not self.batches.currentData():
            return
        answer = QMessageBox.question(self,'删除导入批次',
            '删除此批次的本地记录？历史分析将标记依据已变化，之后的查询不再包含这些记录。',
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.deletion_requested.emit(self.batches.currentData())

    def confirm_clear(self):
        if not self.allowed:
            return
        choice = QMessageBox.question(self, '清空当前账户账单',
            '删除当前账户的全部导入记录与个人分类规则？此操作不可撤销。\n不会影响模拟余额、转账记录或公开理财资料。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if choice == QMessageBox.StandardButton.Yes:
            self.clear_requested.emit()

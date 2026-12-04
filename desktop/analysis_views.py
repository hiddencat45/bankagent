"""Chart controls shared by chat receipts and dedicated analysis pages."""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QComboBox, QTabWidget, QScrollArea
from PySide6.QtCore import Qt, Signal
from desktop.charts import BarChart, TrendChart, TimelineChart, amount
from decimal import Decimal


def note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName('muted')
    return label


def scroll(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return area


class StatementCharts(QTabWidget):
    selected = Signal(dict)
    selection_cleared = Signal()
    def __init__(self):
        super().__init__()
        self.categories = BarChart()
        self.categories.setObjectName('categoryChart')
        category = QWidget()
        box = QVBoxLayout(category)
        self.category_layout = box
        box.setContentsMargins(0, 4, 0, 0)
        box.addWidget(scroll(self.categories))
        self.category_note = note('蓝色表示本期关联退款超过消费。')
        self.category_note.hide()
        box.addWidget(self.category_note)
        self.addTab(category, '消费分析')
        trend = QWidget()
        box = QVBoxLayout(trend)
        box.setContentsMargins(0, 4, 0, 0)
        self.mode = QComboBox()
        self.mode.addItems(['流入 / 流出', '净流入'])
        self.trend = TrendChart()
        self.scope = note('')
        box.addWidget(self.mode)
        box.addWidget(self.trend)
        box.addWidget(self.scope)
        box.addStretch()
        self.addTab(trend, '收支趋势')
        self.mode.currentIndexChanged.connect(self.refresh_trend)
        self.setMinimumHeight(250)
        self.setMaximumHeight(330)
        self.data = {}
        self.currentChanged.connect(self.resize_chart)

    def set_data(self, data):
        self.data = data
        from desktop.statement_visuals import StatementVisuals
        previous = self.category_layout.takeAt(0).widget()
        previous.deleteLater()
        self.visuals = StatementVisuals(data)
        self.visuals.selected.connect(self.selected.emit)
        self.visuals.selection_cleared.connect(self.selection_cleared.emit)
        self.category_layout.insertWidget(0, self.visuals)
        self.categories = self.visuals.categories
        self.category_note.setVisible(any(row['amount_minor'] < 0 for row in data.get('by_category', [])))
        self.refresh_trend()
        self.resize_chart()

    def resize_chart(self):
        height = 300 if self.currentIndex() else (max(298,128+48*len(self.data.get('by_category', [])))
            +(235 if self.width()<700 else 0))
        self.setFixedHeight(height)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.resize_chart()

    def refresh_trend(self):
        trend = self.data.get('cash_trend') or {}
        self.trend.set_data(trend.get('points', []), self.mode.currentIndex() == 1)
        self.scope.setText(('净流入' if self.mode.currentIndex() else '绿：流入 · 橙：流出') if trend else '')


class ProductComparison(QWidget):
    def __init__(self, products=()):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.mode = QComboBox()
        self.mode.addItems(['合同常规年费', '最低持有期'])
        self.chart = BarChart()
        self.description = note('')
        box.addWidget(self.mode)
        box.addWidget(self.chart)
        box.addWidget(self.description)
        self.mode.currentIndexChanged.connect(self.refresh)
        self.set_products(products)

    def set_products(self, products):
        self.products = list(products)
        self.refresh()

    def refresh(self):
        fees = self.mode.currentIndex() == 0
        self.chart.set_rows([{'label': p['short_name'],
            'value': p.get('regular_fee_bps') if fees else p.get('hold_days'),
            'text': (f"{Decimal(p['regular_fee_bps']) / 100:.2f}% / 年" if p.get('regular_fee_bps') is not None else '待核实')
                    if fees else ('不设封闭期' if p.get('hold_days') == 0 else f"{p['hold_days']} 天" if p.get('hold_days') is not None else '待核实')}
            for p in self.products])
        self.description.setText('常规年费合计；不含业绩报酬等其他费用，完整费用见条款。' if fees else
                                 '最低持有期不等于到账等待时间；不设封闭期也不代表即时可取。')


class PlanTimeline(QWidget):
    def __init__(self):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.title, self.state = note(''), note('')
        self.paths = QComboBox()
        self.chart = TimelineChart()
        self.caption = note('')
        for widget in (self.title, self.state, self.paths, self.chart, self.caption):
            box.addWidget(widget)
        self.paths.currentIndexChanged.connect(self.change_path)
        self.data = {}

    def set_data(self, name, timeline):
        self.data = timeline or {}
        self.title.setText(name)
        self.paths.blockSignals(True)
        self.paths.clear()
        for path in self.data.get('paths', []):
            self.paths.addItem(path['label'])
        self.paths.blockSignals(False)
        self.paths.setVisible(bool(self.paths.count()))
        self.chart.setVisible(bool(self.paths.count()))
        state = {'matched': '日期条件通过', 'excluded': '日期条件不满足', 'review': '日期条件待核实'}.get(self.data.get('status'), '请先确认用钱日期')
        self.state.setText(state + '\n' + (self.data.get('unknown') or self.data.get('note', '')))
        self.state.setToolTip(self.data.get('reason', ''))
        self.change_path(0)

    def change_path(self, index):
        paths = self.data.get('paths', [])
        path = paths[index] if 0 <= index < len(paths) else None
        self.chart.set_data(path['nodes'] if path else [], self.data.get('deadline'))
        self.caption.setText(('该情形测算可安排用钱日：' + path['spend_on'] + '\n' if path else '')
            + '节点来自条款与交易日历测算，不是实际交易或到账记录。\n'
            + ' · '.join(self.data.get(k) or '待核实' for k in ('channel', 'version')))


class PlanCharts(QTabWidget):
    """Read the selected snapshot only; never refresh its facts from today's catalog."""
    def __init__(self):
        super().__init__()
        self.rows = []
        comparison = QWidget()
        box = QVBoxLayout(comparison)
        self.comparison = ProductComparison()
        box.addWidget(note('按本方案顺序展示前三款符合条件的产品；没有符合项时展示前三款供核对。'))
        box.addWidget(self.comparison)
        box.addStretch()
        self.addTab(scroll(comparison), '费用与持有期')
        timeline = QWidget()
        box = QVBoxLayout(timeline)
        self.product = QComboBox()
        self.product.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.product.setMinimumContentsLength(12)
        self.timeline = PlanTimeline()
        box.addWidget(self.product)
        box.addWidget(self.timeline)
        box.addStretch()
        self.addTab(scroll(timeline), '申赎到账时间轴')
        self.product.currentIndexChanged.connect(self.select_product)
        self.setFixedHeight(460)

    def set_rows(self, rows):
        self.rows = sorted(rows, key=lambda r: (r.get('recommendation_rank') or 999, r['product_code']))
        matched = [r for r in self.rows if r.get('match_status') == 'matched']
        comparison = (matched or self.rows)[:3]
        self.comparison.set_products([self.metrics(row) for row in comparison])
        self.product.blockSignals(True)
        self.product.clear()
        for row in self.rows:
            name = self.metrics(row)['short_name']
            self.product.addItem(name + ' · ' + row['product_code'], row['product_code'])
        self.product.blockSignals(False)
        self.select_product(0)

    @staticmethod
    def metrics(row):
        return row.get('comparison_metrics') or {'short_name': row['product_code']}

    def select_code(self, code):
        self.product.setCurrentIndex(self.product.findData(code))

    def select_product(self, index):
        row = self.rows[index] if 0 <= index < len(self.rows) else None
        self.timeline.set_data(self.metrics(row)['short_name'] if row else '尚无产品',
                               row.get('timeline') if row else None)

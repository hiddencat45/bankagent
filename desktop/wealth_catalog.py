"""Browse and compare exact catalog shares without starting a recommendation."""
from decimal import Decimal
from html import escape
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QWidget, QFrame, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QGridLayout, QLineEdit, QComboBox, QSizePolicy)
from desktop.client import money
from bankagent.banking.wealth_contracts import contract_for


def text(value, role='wealthHint'):
    item = QLabel(str(value))
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(True)
    item.setObjectName(role)
    item.setMinimumWidth(0)
    return item


def panel():
    frame = QFrame()
    frame.setObjectName('wealthPanel')
    box = QVBoxLayout(frame)
    box.setContentsMargins(20, 18, 20, 18)
    box.setSpacing(14)
    return frame, box


def hold_label(product):
    days = product['hold_days']
    return f'至少 {days} 天' if days else '不设封闭期'


def fee_label(product):
    rate = product.get('regular_fee_bps')
    return f'{Decimal(rate) / 100:.2f}% / 年' if rate is not None else '待核实'


def metric(title, value):
    widget = QWidget()
    widget.setObjectName('wealthMetricGroup')
    box = QVBoxLayout(widget)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(6)
    box.addWidget(text(title, 'wealthCaption'))
    box.addWidget(text(value, 'wealthMetric'))
    return widget


class ProductCards(QWidget):
    itemSelectionChanged = Signal()
    geometryChanged = Signal()
    view_changed = Signal()
    ask_requested = Signal(int)
    detail_requested = Signal(int)

    def __init__(self):
        super().__init__()
        self.row = -1
        self.page = 0
        self.products = []
        self.cards = []
        self.filtered = []
        self.chosen = set()
        self.allowed = False
        self.columns = 3
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(20)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索产品、份额代码或管理人')
        self.search.setClearButtonEnabled(True)
        self.risk = QComboBox()
        for name, value in [('全部风险', None), ('管理人 R1', 1), ('管理人 R2', 2), ('管理人 R3', 3)]:
            self.risk.addItem(name, value)
        self.holding = QComboBox()
        for name, value in [('全部持有期', None), ('不设封闭期', 0), ('7 天以内', 7), ('30 天以内', 30), ('30 天以上', -1)]:
            self.holding.addItem(name, value)
        self.reset = QPushButton('重置')
        filters.addWidget(self.search, 3)
        filters.addWidget(self.risk, 1)
        filters.addWidget(self.holding, 1)
        filters.addWidget(self.reset)
        outer.addLayout(filters)
        self.count = text('正在读取产品', 'wealthCaption')
        self.browse = QWidget()
        listing = QVBoxLayout(self.browse)
        listing.setContentsMargins(0,0,0,0)
        listing.setSpacing(14)
        outer.addWidget(self.browse)
        listing.addWidget(self.count)
        self.box = QGridLayout()
        self.box.setSpacing(18)
        listing.addLayout(self.box)
        self.empty = text('没有符合这些浏览条件的产品。可以清除关键词或放宽筛选。')
        listing.addWidget(self.empty)
        pager = QHBoxLayout()
        self.previous, self.next = QPushButton('上一页'), QPushButton('下一页')
        self.pagination = text('1 / 1')
        pager.addStretch()
        for item in (self.previous, self.pagination, self.next):
            pager.addWidget(item)
        pager.addStretch()
        listing.addLayout(pager)
        tray, tray_box = panel()
        tray_row = QHBoxLayout()
        self.selection = text('已选 0 款 · 最多比较 3 款')
        self.clear_selection = QPushButton('清空')
        self.compare = QPushButton('开始对比')
        self.compare.setObjectName('primary')
        tray_row.addWidget(self.selection, 1)
        tray_row.addWidget(self.clear_selection)
        tray_row.addWidget(self.compare)
        tray_box.addLayout(tray_row)
        listing.addWidget(tray)
        self.matrix = None
        self.search.textChanged.connect(self.apply_filters)
        self.risk.currentIndexChanged.connect(self.apply_filters)
        self.holding.currentIndexChanged.connect(self.apply_filters)
        self.reset.clicked.connect(self.reset_filters)
        self.previous.clicked.connect(lambda: self.show_page(self.page - 1))
        self.next.clicked.connect(lambda: self.show_page(self.page + 1))
        self.clear_selection.clicked.connect(self.clear_comparison)
        self.compare.clicked.connect(self.show_comparison)
        self.update_selection()

    def rowCount(self):
        return len(self.products)

    def currentRow(self):
        return self.row

    def setRowCount(self, count):
        assert count == 0
        self.products = []
        self.row = -1
        self.chosen.clear()
        self.reset_filters()

    def populate(self, products, recommendations):
        code = self.products[self.row]['code'] if 0 <= self.row < len(self.products) else None
        self.products = list(products)
        self.row = next((i for i, p in enumerate(products) if p['code'] == code), -1)
        self.chosen.intersection_update(p['code'] for p in products)
        self.apply_filters(reset_page=False)

    def reset_filters(self):
        for widget in (self.search, self.risk, self.holding):
            widget.blockSignals(True)
        self.search.clear()
        self.risk.setCurrentIndex(0)
        self.holding.setCurrentIndex(0)
        for widget in (self.search, self.risk, self.holding):
            widget.blockSignals(False)
        self.apply_filters()

    def apply_filters(self, *args, reset_page=True):
        was_comparing = self.matrix is not None
        self.close_comparison()
        query = self.search.text().strip().casefold()
        risk, days = self.risk.currentData(), self.holding.currentData()
        self.filtered = [i for i, p in enumerate(self.products)
                         if query in (p['name'] + p['short_name'] + p['issuer'] + p['code']).casefold()
                         and (risk is None or p['issuer_risk'] == risk)
                         and (days is None or (p['hold_days'] > 30 if days == -1 else p['hold_days'] <= days))]
        self.show_page(0 if reset_page else self.page)
        if was_comparing and not reset_page and len(self.chosen) >= 2:
            self.build_comparison()

    def show_page(self, page):
        while self.box.count():
            item = self.box.takeAt(0).widget()
            item.hide()
            item.deleteLater()
        self.cards = []
        self.columns = 3 if self.width() >= 1030 else 2 if self.width() >= 650 else 1
        total = max(1, (len(self.filtered) + self.columns - 1) // self.columns)
        self.page = max(0, min(page, total - 1))
        self.visible_indices = self.filtered[self.page * self.columns:(self.page + 1) * self.columns]
        for col in range(3):
            self.box.setColumnStretch(col, 1 if col < self.columns else 0)
        for column, index in enumerate(self.visible_indices):
            product = self.products[index]
            card, box = panel()
            card.setObjectName('wealthProduct')
            title = text(product['short_name'], 'wealthName')
            title.setMinimumHeight(50)
            box.addWidget(title)
            doc = contract_for(product)
            box.addWidget(text(f"{product['code']}  ·  " + (doc['channel'] if doc else '渠道待核实'), 'wealthCaption'))
            box.addWidget(text(f"管理人 R{product['issuer_risk']}  ·  非保本", 'wealthTag'))
            box.addSpacing(8)
            for label, value in [('持有要求', hold_label(product)),
                                 ('起购门槛', money(product['minimum_minor']) + ' 元'),
                                 ('常规年费率', fee_label(product))]:
                row = QHBoxLayout()
                row.addWidget(text(label), 1)
                row.addWidget(text(value, 'wealthMetric'), 1)
                box.addLayout(row)
            box.addSpacing(8)
            detail = QPushButton('条款与历史表现  ↗')
            detail.setObjectName('quietAction')
            detail.clicked.connect(lambda checked=False, i=index: self.detail_requested.emit(i))
            box.addWidget(detail)
            actions = QHBoxLayout()
            ask, compare = QPushButton('问这款'), QPushButton('移出对比' if product['code'] in self.chosen else '加入对比')
            ask.setAccessibleName('问这款 ' + product['code'])
            compare.setAccessibleName('对比 ' + product['code'])
            ask.clicked.connect(lambda checked=False, i=index: self.ask_requested.emit(i))
            compare.clicked.connect(lambda checked=False, code=product['code']: self.toggle_comparison(code))
            for button in (detail, ask, compare):
                button.setEnabled(self.allowed)
            actions.addWidget(ask)
            actions.addWidget(compare)
            box.addLayout(actions)
            self.cards.append(card)
            self.box.addWidget(card, 0, column)
            card.ensurePolished()
            card.setMinimumHeight(card.minimumSizeHint().height())
            card.show()
        self.empty.setVisible(not self.filtered)
        self.count.setText(f'{len(self.filtered)} 款产品' + (f' · 全部 {len(self.products)} 款' if len(self.filtered) != len(self.products) else ''))
        self.pagination.setText(f'{self.page + 1} / {total}')
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page < total - 1)
        self.update_selection()
        self.layout().invalidate()
        self.setMinimumHeight(self.layout().minimumSize().height())
        self.updateGeometry()
        self.geometryChanged.emit()
        QTimer.singleShot(0, self.refresh_geometry)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.refresh_geometry)

    def refresh_geometry(self):
        # Qt ignores hidden descendants when the catalog is populated off-page.
        # Recompute after it is shown before the outer stack fixes its height.
        self.box.invalidate()
        self.layout().invalidate()
        self.setMinimumHeight(self.layout().minimumSize().height())
        self.updateGeometry()
        self.geometryChanged.emit()

    def selectRow(self, row):
        if not 0 <= row < len(self.products):
            return
        self.row = row
        if row in self.filtered:
            page = self.filtered.index(row) // self.columns
            if self.page != page:
                self.show_page(page)
        self.itemSelectionChanged.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        columns = 3 if self.width() >= 1030 else 2 if self.width() >= 650 else 1
        if columns != self.columns:
            QTimer.singleShot(0, lambda: self.show_page(self.page))

    def toggle_comparison(self, code):
        if not self.allowed:
            return
        if code in self.chosen:
            self.chosen.remove(code)
        elif len(self.chosen) < 3:
            self.chosen.add(code)
        else:
            self.selection.setText('已选 3 款，请先移出一款再添加。')
            return
        self.show_page(self.page)

    def clear_comparison(self):
        self.chosen.clear()
        self.show_page(self.page)

    def update_selection(self):
        names = [p['short_name'] for p in self.products if p['code'] in self.chosen]
        self.selection.setText(f'已选 {len(names)} 款 · 最多比较 3 款' + ('\n' + '、'.join(names) if names else ''))
        if self.matrix:
            self.matrix.setEnabled(self.allowed)
        self.compare.setEnabled(self.allowed and len(names) >= 2)
        self.clear_selection.setEnabled(bool(names))

    def set_available(self, allowed):
        self.allowed = allowed
        for card in self.cards:
            for button in card.findChildren(QPushButton):
                button.setEnabled(allowed)
        self.update_selection()

    def show_comparison(self):
        if not self.allowed or len(self.chosen) < 2:
            return
        self.close_comparison()
        self.build_comparison()
        self.view_changed.emit()

    def return_to_list(self):
        self.close_comparison()
        self.view_changed.emit()

    def close_comparison(self):
        if self.matrix is None:
            return
        self.layout().removeWidget(self.matrix)
        self.matrix.hide()
        self.matrix.deleteLater()
        self.matrix = None
        self.browse.show()
        self.refresh_geometry()

    def build_comparison(self):
        from desktop.analysis_views import ProductComparison
        selected = [(i,p) for i,p in enumerate(self.products) if p['code'] in self.chosen]
        self.matrix, box = panel()
        self.matrix.setObjectName('comparisonMatrix')
        top = QHBoxLayout()
        top.addWidget(text('产品条款对照', 'wealthSection'), 1)
        top.addWidget(text(f'已选 {len(selected)} / 3', 'wealthCaption'))
        back = QPushButton('返回产品列表')
        back.clicked.connect(self.return_to_list)
        top.addWidget(back)
        box.addLayout(top)
        grid = QGridLayout()
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        box.addLayout(grid)
        titles = ['产品 / 份额', '份额代码', '销售渠道', '风险等级', '最低持有期', '起购金额', '常规年费率', '资料日期']
        for row, title in enumerate(titles):
            label = text(title, 'matrixCaption')
            label.setProperty('band',row%2==0)
            grid.addWidget(label, row, 0)
        for col, (index, product) in enumerate(selected, 1):
            doc = contract_for(product)
            values = [product['short_name'], product['code'], doc['channel'] if doc else '待核实',
                      f"管理人 R{product['issuer_risk']}  ·  非保本", hold_label(product),
                      '¥ '+money(product['minimum_minor']), fee_label(product), doc['version'] if doc else '待核实']
            for row, value in enumerate(values):
                role = 'matrixProduct' if row == 0 else 'matrixKey' if row in (4,6) else 'matrixValue'
                cell = text(value,role);cell.setProperty('band',row%2==0)
                if row == 6:
                    cell.setToolTip(product['fee'])
                grid.addWidget(cell,row,col)
            source = QLabel('<a style="color:#285943" href="' + escape(product['source'], quote=True) + '">官方原文 ↗</a>')
            source.setOpenExternalLinks(True)
            grid.addWidget(source, len(titles), col)
            actions = QHBoxLayout()
            for title, signal in [('条款详情',self.detail_requested), ('问这款',self.ask_requested)]:
                button = QPushButton(title)
                button.setAccessibleName(title+' '+product['code'])
                if title == '问这款':
                    button.setObjectName('primary')
                button.clicked.connect(lambda checked=False, i=index, s=signal:s.emit(i))
                actions.addWidget(button)
            actions.addStretch()
            grid.addLayout(actions, len(titles)+1, col)
            grid.setColumnStretch(col, 1)
        graph_toggle = QPushButton('展开费用与持有期图表')
        graph_toggle.setCheckable(True)
        box.addWidget(graph_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        graph = ProductComparison([p for _,p in selected])
        graph.hide()
        box.addWidget(graph)
        graph_toggle.toggled.connect(graph.setVisible)
        graph_toggle.toggled.connect(lambda shown: graph_toggle.setText('收起图表' if shown else '展开费用与持有期图表'))
        graph_toggle.toggled.connect(lambda _: self.refresh_geometry())
        self.browse.hide()
        self.layout().addWidget(self.matrix)
        self.matrix.show()
        self.matrix.setEnabled(self.allowed)
        self.refresh_geometry()

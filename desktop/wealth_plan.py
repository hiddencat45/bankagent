"""Readable plan snapshots; adoption goes through the existing Agent."""
from html import escape
from PySide6.QtCore import Signal, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QTabBar, QTextBrowser, QBoxLayout)
from desktop.statements import money
from desktop.wealth_catalog import text, panel, metric, hold_label, fee_label
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import contract_for
from desktop.analysis_views import PlanCharts

STATUS = {'matched': '符合条件', 'excluded': '不符合条件', 'review': '待核实'}


def condition_text(snapshot):
    if not snapshot:
        return '尚无方案'
    terms = snapshot['conditions']
    return (f"{terms.get('fund_purpose') or '未指定用途'} · 比较金额 {money(terms['budget_minor'])} 元 · "
            f"用钱日期 {terms.get('need_on') or '未指定'} · {terms.get('priority') or '综合比较'}")


class PlanPanel(QWidget):
    context_changed = Signal()
    geometry_changed = Signal()
    reply_requested = Signal(str)
    question_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.context = None
        self.latest_context = None
        self.historical = False
        self.rows = []
        self.view = 'current'
        self.allowed = False
        self.page = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        header = QHBoxLayout()
        self.heading = text('我的资金计划', 'wealthSection')
        header.addWidget(self.heading, 1)
        self.return_latest = QPushButton('返回当前计划')
        self.return_latest.clicked.connect(lambda: self.set_context(self.latest_context))
        header.addWidget(self.return_latest)
        self.edit = QPushButton('修改条件')
        self.edit.clicked.connect(lambda: self.question_requested.emit('我想调整这笔资金计划的条件：'))
        header.addWidget(self.edit)
        layout.addLayout(header)
        self.metrics = QHBoxLayout()
        layout.addLayout(self.metrics)
        self.versions = QTabBar()
        self.versions.setExpanding(False)
        self.versions.currentChanged.connect(self.change_version)
        layout.addWidget(self.versions)
        self.trial_banner, banner = panel()
        self.trial_banner.setObjectName('wealthTrial')
        row = QHBoxLayout()
        self.trial_text = text('')
        row.addWidget(self.trial_text, 1)
        self.discard, self.adopt = QPushButton('放弃试算'), QPushButton('采用试算方案')
        self.adopt.setObjectName('primary')
        self.discard.clicked.connect(lambda: self.reply_requested.emit('放弃试算'))
        self.adopt.clicked.connect(lambda: self.reply_requested.emit('采用试算方案'))
        row.addWidget(self.discard)
        row.addWidget(self.adopt)
        banner.addLayout(row)
        layout.addWidget(self.trial_banner)
        self.chart_toggle = QPushButton('查看图表分析：费用、持有期与申赎时间轴')
        self.chart_toggle.setCheckable(True)
        self.charts = PlanCharts()
        self.charts.hide()
        self.chart_toggle.toggled.connect(self.charts.setVisible)
        self.chart_toggle.toggled.connect(lambda _: QTimer.singleShot(0, self.refresh_geometry))
        layout.addWidget(self.chart_toggle)
        layout.addWidget(self.charts)
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.setSpacing(20)
        left = QWidget()
        cards = QVBoxLayout(left)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(14)
        cards.addWidget(text('候选产品', 'wealthSection'))
        self.groups = QTabBar()
        self.groups.setExpanding(False)
        for status, name in STATUS.items():
            i = self.groups.addTab(name)
            self.groups.setTabData(i, status)
        self.groups.currentChanged.connect(self.change_group)
        cards.addWidget(self.groups)
        self.card_box = QVBoxLayout()
        self.card_box.setSpacing(14)
        cards.addLayout(self.card_box)
        self.empty = text('')
        cards.addWidget(self.empty)
        pager = QHBoxLayout()
        self.previous, self.next = QPushButton('上一页'), QPushButton('下一页')
        self.pagination = text('')
        self.previous.clicked.connect(lambda: self.show_page(self.page - 1))
        self.next.clicked.connect(lambda: self.show_page(self.page + 1))
        for item in (self.previous, self.pagination, self.next):
            pager.addWidget(item)
        cards.addLayout(pager)
        cards.addStretch()
        self.body.addWidget(left, 2)
        self.aside = QWidget()
        side = QVBoxLayout(self.aside)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(16)
        difference, diff_box = panel()
        diff_box.addWidget(text('方案变化', 'wealthSection'))
        self.changes = text('')
        diff_box.addWidget(self.changes)
        side.addWidget(difference)
        evidence, evidence_box = panel()
        evidence_box.addWidget(text('条款依据', 'wealthSection'))
        self.evidence_title = text('选择产品查看依据')
        evidence_box.addWidget(self.evidence_title)
        self.sections = {}
        for key, title in [('reasons', '完整筛选与排序理由'), ('application', '赎回申请与截止时间'),
                           ('cash', '确认与到账规则'), ('fees', '费用说明')]:
            toggle = QPushButton(title + '  ›')
            toggle.setObjectName('wealthDisclosure')
            toggle.setCheckable(True)
            content = QTextBrowser()
            content.setOpenExternalLinks(True)
            content.setMinimumHeight(130)
            content.setMaximumHeight(220)
            content.hide()
            toggle.toggled.connect(lambda checked, w=content: (w.setVisible(checked), self.geometry_changed.emit()))
            evidence_box.addWidget(toggle)
            evidence_box.addWidget(content)
            self.sections[key] = (toggle, content)
        self.source = QTextBrowser()
        self.source.setOpenExternalLinks(True)
        self.source.setMaximumHeight(80)
        evidence_box.addWidget(self.source)
        side.addWidget(evidence)
        side.addStretch()
        self.body.addWidget(self.aside, 1)
        layout.addLayout(self.body)
        self.summary = text('', 'wealthCaption')
        layout.addWidget(self.summary)
        self.clear()

    def set_context(self, context, *, historical=False):
        self.historical = historical and context != self.latest_context
        if not historical:
            self.latest_context = context
        self.return_latest.setVisible(self.historical and self.latest_context is not None)
        self.context = context
        self.versions.blockSignals(True)
        while self.versions.count():
            self.versions.removeTab(0)
        selected = context.get('view') or ('trial' if context['mode'] == 'trial' else 'current')
        for key, name in [('current', '当前方案'), ('trial', '临时试算'), ('previous', '上一方案')]:
            if context.get(key):
                index = self.versions.addTab(name)
                self.versions.setTabData(index, key)
                if key == selected:
                    self.versions.setCurrentIndex(index)
        self.versions.blockSignals(False)
        self.change_version(self.versions.currentIndex())
        self.context_changed.emit()

    def change_version(self, index):
        if self.context is None or index < 0:
            return
        self.view = self.versions.tabData(index)
        snapshot = self.context[self.view]
        terms = snapshot['conditions']
        self.heading.setText((terms.get('fund_purpose') or '我的') + '资金计划 · ' + self.context['plan_id'])
        if self.historical:
            self.heading.setText(self.heading.text() + '（历史回执，只读）')
        while self.metrics.count():
            self.metrics.takeAt(0).widget().deleteLater()
        for title, value in [('比较金额', '¥ ' + money(terms['budget_minor'])),
                             ('用钱日期', terms.get('need_on') or '待明确'),
                             ('风险回答', terms.get('answers', {}).get('loss') or terms.get('loss') or '见已确认条件'),
                             ('排序偏好', terms.get('priority') or '综合比较')]:
            self.metrics.addWidget(metric(title, value), 1)
        self.trial_banner.setVisible(self.view == 'trial')
        if self.view == 'trial':
            self.trial_text.setText('正在试算：' + (self.context['current']['conditions'].get('need_on') or '未指定日期')
                                    + ' → ' + (terms.get('need_on') or '未指定日期') + '\n原方案保持不变，采用后才更新。')
            if self.historical:
                self.trial_text.setText('这是当时的试算记录。请返回当前计划核对最新条件，不能从历史回执采用方案。')
        self.rows = sorted(snapshot['products'], key=lambda r: (r.get('recommendation_rank') or 999, r['product_code']))
        self.charts.set_rows(self.rows)
        self.groups.blockSignals(True)
        first = None
        for index, (status, name) in enumerate(STATUS.items()):
            count = sum(row.get('match_status') == status for row in self.rows)
            self.groups.setTabText(index, f'{name} {count}')
            if count and first is None:
                first = index
        self.groups.setCurrentIndex(first or 0)
        self.groups.blockSignals(False)
        self.show_changes(snapshot)
        self.summary.setText(f"计算基准日 {snapshot.get('computed_on') or '待核对'} · 用钱日期 {terms.get('need_on') or '待明确'}"
                             + (' · 上一已确认方案（历史结果）' if self.view == 'previous' else '')
                             + '\n按已核验条款与本次条件比较，实际在售与个人到账以渠道为准。')
        if cash := snapshot.get('statement_reference'):
            self.summary.setText(self.summary.text() + f"\n现金流参考：{cash['start']} 至 {cash['end']} · 账单版本 {cash['dataset_version']}；金额由用户确认。")
        self.set_available(self.allowed)
        self.show_page(0)

    def show_changes(self, snapshot):
        before = self.context.get('current') if self.view == 'trial' else self.context.get('previous')
        after = self.context.get('current') if self.view == 'previous' else snapshot
        if not before:
            self.changes.setText('这是当前已确认方案。\n修改条件时会先生成临时试算。')
            return
        old = {r['product_code']: r for r in before['products']}
        new = {r['product_code']: r for r in after['products']}
        entered = sum(r.get('match_status') == 'matched' and old.get(code, {}).get('match_status') != 'matched' for code, r in new.items())
        exited = sum(r.get('match_status') == 'matched' and new.get(code, {}).get('match_status') != 'matched' for code, r in old.items())
        ranked = sum(r.get('recommendation_rank') != old.get(code, {}).get('recommendation_rank') for code, r in new.items())
        self.changes.setText(f"用钱日期\n{before['conditions'].get('need_on') or '未指定'} → {after['conditions'].get('need_on') or '未指定'}"
                             + f'\n\n{entered} 款进入候选\n{exited} 款退出候选\n{ranked} 款优先名次变化')

    def change_group(self, index):
        self.show_page(0)

    def show_page(self, page):
        while self.card_box.count():
            widget = self.card_box.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        status = self.groups.tabData(self.groups.currentIndex())
        filtered = [r for r in self.rows if r.get('match_status') == status]
        total = max(1, (len(filtered) + 1) // 2)
        self.page = max(0, min(page, total - 1))
        self.visible_rows = filtered[self.page * 2:self.page * 2 + 2]
        self.action_buttons = []
        for row in self.visible_rows:
            product = PRODUCT_BY_CODE[row['product_code']]
            card, box = panel()
            title = QHBoxLayout()
            rank = row.get('recommendation_rank')
            title.addWidget(text((f'{rank:02d}  ' if rank else '') + product['short_name'], 'wealthName'), 1)
            title.addWidget(text(STATUS[status], 'wealthTag'))
            box.addLayout(title)
            subtitle = row.get('recommendation_label') or {'matched': '通过本方案的条件筛选', 'excluded': '存在不满足的条件，请查看具体原因', 'review': '依据不足，暂不作确定推荐'}[status]
            box.addWidget(text(subtitle))
            values = QHBoxLayout()
            values.addWidget(metric('合同常规费用', fee_label(product)), 1)
            values.addWidget(metric('持有要求', hold_label(product)), 1)
            values.addWidget(metric('管理人风险', f"R{product['issuer_risk']}"), 1)
            box.addLayout(values)
            box.addWidget(text('常规费率合计；业绩报酬等其他费用见条款。', 'wealthCaption'))
            actions = QHBoxLayout()
            reason = QPushButton('查看排序与筛选依据' if status == 'matched' else '查看原因与缺失资料')
            reason.setObjectName('quietAction')
            reason.clicked.connect(lambda checked=False, data=row: self.show_evidence(data, expand=True))
            actions.addWidget(reason, 1)
            ask = QPushButton('问这款')
            ask.clicked.connect(lambda checked=False, data=row: self.question_requested.emit(
                f"我想了解{data.get('channel', '')}渠道的份额 {data['product_code']} 的条款："))
            ask.setEnabled(self.allowed)
            self.action_buttons.append(ask)
            actions.addWidget(ask)
            box.addLayout(actions)
            self.card_box.addWidget(card)
            card.ensurePolished()
            card.setMinimumHeight(card.minimumSizeHint().height())
            card.show()
        self.empty.setVisible(not filtered)
        self.empty.setText('这一组没有产品。可切换查看其他结论，或修改资金计划条件。' if self.context else '还没有资金计划。点击“按资金计划比较”，确认金额与用钱安排后开始。')
        self.pagination.setText(f'{self.page + 1} / {total}')
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page < total - 1)
        self.show_evidence(self.visible_rows[0] if self.visible_rows else None)
        self.geometry_changed.emit()
        QTimer.singleShot(0, self.refresh_geometry)

    def show_evidence(self, row, expand=False):
        for toggle, content in self.sections.values():
            toggle.setChecked(False)
            content.clear()
            toggle.setEnabled(bool(row))
        self.source.clear()
        self.evidence_title.setText(PRODUCT_BY_CODE[row['product_code']]['short_name'] if row else '选择产品查看依据')
        self.charts.select_code(row['product_code'] if row else None)
        if not row:
            return
        reasons = list(dict.fromkeys(row.get('recommendation_reasons', []) + row.get('reasons', []) + row.get('notes', [])))
        self.sections['reasons'][1].setHtml('<p>' + '</p><p>'.join(escape(r) for r in reasons) + '</p>')
        doc = contract_for(PRODUCT_BY_CODE[row['product_code']])
        exact = doc and all(doc.get(k) == row.get(k) for k in ('source', 'version', 'channel'))
        for topic in ('application', 'cash', 'fees'):
            passage = doc['passages'].get(topic) if exact else None
            self.sections[topic][1].setPlainText(passage['locator'] + '\n' + passage['text'] if passage else
                                               '此方案未携带可匹配的条款版本，请核对完整筛选依据与来源，不能套用其他版本。')
        source = row.get('source', '')
        label = escape(row.get('channel', '') + ' · ' + row.get('version', ''))
        self.source.setHtml(label + ('<br><a href="' + escape(source, quote=True) + '">查看官方条款原文 ↗</a>' if source.startswith('https://') else '<br>条款来源待核实'))
        self.sections['reasons'][0].setChecked(expand)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.body.setDirection(QBoxLayout.Direction.LeftToRight if self.width() >= 920 else QBoxLayout.Direction.TopToBottom)
        if event.size().width() != event.oldSize().width():
            QTimer.singleShot(0, self.refresh_geometry)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.refresh_geometry)

    def refresh_geometry(self):
        self.layout().invalidate()
        self.setMinimumHeight(self.layout().minimumSize().height())
        self.updateGeometry()
        self.geometry_changed.emit()

    def set_available(self, allowed):
        self.allowed = allowed
        self.edit.setEnabled(allowed and bool(self.context) and not self.historical)
        for button in (self.adopt, self.discard):
            button.setEnabled(allowed and not self.historical and self.view == 'trial' and bool(self.context and self.context.get('trial')))
        for button in getattr(self, 'action_buttons', []):
            button.setEnabled(allowed)

    def clear(self):
        self.context = None
        self.latest_context = None
        self.historical = False
        self.return_latest.hide()
        self.rows = []
        self.charts.set_rows([])
        self.chart_toggle.setChecked(False)
        self.view = 'current'
        self.heading.setText('我的资金计划')
        self.versions.blockSignals(True)
        while self.versions.count():
            self.versions.removeTab(0)
        self.versions.blockSignals(False)
        while self.metrics.count():
            self.metrics.takeAt(0).widget().deleteLater()
        self.trial_banner.hide()
        self.changes.setText('确认比较金额与条件后，才会建立方案。')
        self.summary.clear()
        for i, name in enumerate(STATUS.values()):
            self.groups.setTabText(i, name + ' 0')
        self.show_page(0)
        self.set_available(self.allowed)

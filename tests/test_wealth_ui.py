"""Catalog identity, read-only comparison and versioned evidence in the new UI."""
from copy import deepcopy
from PySide6.QtWidgets import QDialog, QLabel, QPushButton
from bankagent.banking.wealth import PRODUCTS
from bankagent.banking.wealth_contracts import contract_for
from test_wealth_onboarding import page


def test_search_filter_empty_and_ask_keep_exact_share(page):
    p, app = page
    calls = []
    p.product_question_requested.connect(calls.append)
    p.products.search.setText('5811225439')
    app.processEvents()
    assert [PRODUCTS[i]['code'] for i in p.products.filtered] == ['5811225439']
    button = next(b for b in p.products.cards[0].findChildren(QPushButton) if b.text() == '问这款')
    button.click()
    assert len(calls) == 1 and '5811225439' in calls[0] and '微众银行' in calls[0]
    assert not p.questionnaire.isVisible() and p.data['orders'] == []
    p.products.risk.setCurrentIndex(p.products.risk.findData(1))
    app.processEvents()
    assert not p.products.filtered and p.products.empty.isVisible()
    p.products.reset.click()
    p.products.holding.setCurrentIndex(p.products.holding.findData(7))
    assert all(PRODUCTS[i]['hold_days'] <= 7 for i in p.products.filtered)
    p.products.holding.setCurrentIndex(p.products.holding.findData(-1))
    assert all(PRODUCTS[i]['hold_days'] > 30 for i in p.products.filtered)


def test_comparison_survives_filter_and_refresh_but_not_account_switch(page, monkeypatch):
    p, app = page
    cards = p.products
    codes = [x['code'] for x in PRODUCTS[:4]]
    for code in codes:
        cards.toggle_comparison(code)
    assert cards.chosen == set(codes[:3])
    cards.search.setText('不存在的产品')
    p.set_data(deepcopy(p.data), p.actor)
    assert cards.chosen == set(codes[:3]) and cards.compare.isEnabled()
    contents = []
    def inspect(dialog):
        contents.extend(label.text() for label in dialog.findChildren(QLabel))
        dialog.accept()
    monkeypatch.setattr(QDialog, 'exec', inspect)
    cards.compare.click()
    app.processEvents()
    assert cards.matrix.isVisible() and not contents
    cells = cards.matrix.findChildren(QLabel)
    for product in PRODUCTS[:3]:
        assert any(cell.text()==product['code'] for cell in cells)
        assert any(cell.toolTip()==product['fee'] for cell in cells)
        detail = next(b for b in cards.matrix.findChildren(QPushButton) if b.accessibleName()=='条款详情 '+product['code'])
        contents.clear();detail.click()
        assert '份额代码 '+product['code'] in contents
        assert any('合同常规费用：'+product['fee'] in line for line in contents)
    assert p.data['orders'] == [] and p.data['available_minor'] == 500000
    p.set_available(False)
    cards.toggle_comparison(codes[0])
    assert cards.chosen == set(codes[:3]) and not cards.compare.isEnabled()
    p.set_data(deepcopy(p.data), ('another', 'account'))
    assert not cards.chosen


def test_trial_view_does_not_adopt_and_evidence_requires_exact_version(page):
    p, app = page
    product = PRODUCTS[2]
    doc = contract_for(product)
    row = {'product_code': product['code'], 'match_status': 'matched', 'recommendation_rank': 1,
           'reasons': ['测试方案的确定性筛选依据'], 'channel': doc['channel'], 'version': doc['version'], 'source': doc['source']}
    current = {'conditions': {'budget_minor': 500000, 'need_on': '2026-12-20', 'loss': '接受小幅亏损'},
               'computed_on': '2026-12-02', 'products': [row]}
    trial = deepcopy(current)
    trial['conditions']['need_on'] = '2026-12-15'
    context = {'plan_id': 'P1', 'mode': 'trial', 'current': current, 'trial': trial, 'previous': None}
    baseline = deepcopy(context)
    panel = p.plan_panel
    calls = []
    p.plan_reply_requested.connect(calls.append)
    panel.set_context(context)
    app.processEvents()
    assert p.plan_tab.isChecked() and not p.tabs.isVisible() and panel.view == 'trial'
    assert panel.sections['cash'][1].toPlainText() == doc['passages']['cash']['locator'] + '\n' + doc['passages']['cash']['text']
    assert not panel.sections['cash'][1].isVisible()
    panel.sections['cash'][0].click()
    assert panel.sections['cash'][1].isVisible()
    panel.versions.setCurrentIndex(0)
    assert panel.view == 'current' and not panel.adopt.isEnabled()
    assert context == baseline and not calls
    panel.versions.setCurrentIndex(1)
    panel.adopt.click()
    assert calls == ['采用试算方案'] and context == baseline  # Only the backend can adopt.
    panel.set_available(False)
    panel.adopt.click()
    assert calls == ['采用试算方案']
    changed = deepcopy(row)
    changed['version'] = 'another-version'
    panel.show_evidence(changed)
    assert '不能套用其他版本' in panel.sections['cash'][1].toPlainText()
    assert '测试方案的确定性筛选依据' in panel.sections['reasons'][1].toPlainText()
    assert doc['source'] in panel.source.toHtml()
    panel.clear()
    assert panel.context is None and not panel.rows and not panel.adopt.isEnabled()


def test_simulation_is_opt_in_and_card_actions_are_not_clipped(page):
    p, app = page
    assert not p.simulation_toggle.isChecked()
    assert all(not p.tabs.isTabVisible(i) for i in range(1, 4))
    p.simulation_toggle.click()
    assert all(p.tabs.isTabVisible(i) for i in range(1, 4))
    p.simulation_toggle.click()
    p.resize(760, 900)
    for _ in range(5):
        app.processEvents()
    for card in p.products.cards:
        for button in card.findChildren(QPushButton):
            assert button.height() >= 20 and card.rect().contains(button.geometry())

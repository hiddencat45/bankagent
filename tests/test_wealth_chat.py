"""Wealth cards preserve receipt facts without authorizing transactions."""
from copy import deepcopy
import pytest
from bankagent.banking.wealth import PRODUCTS

NOTICE = ('已读取模拟业务结果，具体金额、筛选理由和订单状态见下方服务端回执。'
          '理财申请已提交不等于成交或到账；未核实真实渠道的在售和到账信息。')


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.chat import ChatView
    app = QApplication.instance() or QApplication([])
    view = ChatView(); view.resize(800, 700); view.show()
    yield view, app
    view.close(); view.deleteLater(); app.processEvents()


def snapshot(valid=False):
    from test_wealth import ANSWERS
    return dict(operation='RECOMMEND_WEALTH', status='COMPLETED', data=dict(
        products=deepcopy(PRODUCTS), profile={'answers':ANSWERS,'recorded_at':'2026-11-01T12:00:00+08:00'} if valid else None, profile_valid=valid, recommendations=[],
        orders=[], lots=[], day='2026-11-01', available_minor=370001, frozen_minor=0,
        holdings_minor=0, waiting_minor=0))


def shown(view):
    from PySide6.QtWidgets import QLabel
    return '\n'.join(w.text() for w in view.findChildren(QLabel) if w.isVisible())


def test_browse_catalog_without_profile_or_questionnaire(chat):
    from PySide6.QtWidgets import QPushButton
    view, app = chat
    receipt = snapshot(False)
    receipt['operation'] = 'QUERY_WEALTH'
    view.add_receipt(receipt, '查看产品')
    app.processEvents()
    assert '3,700.01' in shown(view)
    actions = [b.text() for b in view.findChildren(QPushButton)]
    assert '浏览产品与条款 →' in actions and '开始对话了解需求' not in actions


def test_empty_result_disclosure_and_recovery_buttons(chat):
    from datetime import date
    from PySide6.QtWidgets import QPushButton
    from bankagent.banking.wealth import comparison
    from test_wealth_deadline import profile
    view, app = chat
    receipt = snapshot(True)
    a = profile('2026-12-02')
    receipt['data'].update(comparison(a, date(2026,11,30)), request_answers=a)
    events = []
    view.wealth_opened.connect(lambda *args: events.append(args))
    view.add_receipt(receipt, '筛选结果', thread='empty')
    app.processEvents()
    assert f'确定来不及到账（{len(PRODUCTS)-1}款）' in shown(view) and '仅到账时间待核实（1款）' in shown(view)
    buttons = view.findChildren(QPushButton)
    next(b for b in buttons if b.text()=='查看逐款原因').click()
    app.processEvents()
    assert '最早也要到 2026-12-02' in shown(view)
    next(b for b in buttons if b.text()=='查看最早可用日期').click()
    assert events.pop()==('adjust', {'choice':'最早几号能用上这笔钱','thread':'empty'})
    change = next(b for b in buttons if b.text()=='调整用钱日期')
    change.click()
    assert events==[('adjust', {'choice':'调整用钱日期','thread':'empty'})]
    view.add_receipt(receipt, '再次筛选', thread='empty')
    assert not change.isEnabled()


def test_date_choices_and_confirmation_are_thread_bound(chat):
    from PySide6.QtWidgets import QPushButton
    view, app = chat
    actions = []
    view.wealth_opened.connect(lambda *args: actions.append(args))
    def show(choices):
        view.add_turn([('message',{'text':'选择本次用钱日期','date_replies':choices,'thread_id':'dated'})],str)
        app.processEvents()
        return next(b for b in view.findChildren(QPushButton,'wealthQuickReply') if b.isEnabled())
    select = show(['选2026-12-05','保持原日期'])
    select.click()
    confirm_date = show(['确认改到2026-12-05','保持原日期'])
    assert not select.isEnabled()
    confirm_date.click()
    assert actions==[('adjust',{'choice':s,'thread':'dated'}) for s in ('选2026-12-05','确认改到2026-12-05')]


def test_interview_shortcuts_send_reply_text_without_saving_and_expire(chat):
    from PySide6.QtWidgets import QPushButton
    view,app=chat;replies=[];view.reply_requested.connect(replies.append)
    view.add_message('assistant','这笔钱是否已经扣除了日常开销、近期还款和应急备用金？');app.processEvents()
    buttons=view.findChildren(QPushButton,'wealthQuickReply')
    assert len(buttons)==3
    buttons[0].click();assert replies==['已经扣除并预留']
    view.add_message('user',replies[0]);assert all(not b.isEnabled() for b in buttons)


def test_review_products_are_not_labeled_as_excluded(chat):
    from desktop.preview import PreviewWindow
    from bankagent.banking.wealth import recommend_products
    from test_wealth import ANSWERS
    from datetime import date
    view,app=chat;receipt=snapshot(True)
    receipt['data']['recommendations']=recommend_products({**ANSWERS,'loss':'仅低风险','liquidity':'固定日期'},date(2026,11,1))
    view.add_receipt(receipt,PreviewWindow.summarize(receipt));app.processEvents()
    assert '2 款待补充或核实' in shown(view) and '还需要补充条件' in shown(view)
    assert '低风险不等于保本' in shown(view) and '不能确认匹配' in shown(view)


def test_all_matches_show_only_two_recommendations_and_explicit_comparison(chat):
    from PySide6.QtWidgets import QPushButton,QFrame
    from desktop.preview import PreviewWindow
    from bankagent.banking.wealth import recommend_products
    from datetime import date
    view,app=chat;receipt=snapshot(True)
    receipt['data']['profile']['answers']={**receipt['data']['profile']['answers'],'horizon_days':1095,'priority':'风险优先'}
    receipt['data']['recommendations']=recommend_products(receipt['data']['profile']['answers'],date(2026,11,1))
    view.add_receipt(receipt,PreviewWindow.summarize(receipt));app.processEvents()
    assert '为你优先推荐 2 款产品' in shown(view) and f'{len(PRODUCTS)} 款通过初筛' in shown(view)
    cards=view.findChildren(QFrame,'wealthChatProduct')
    assert sum(c.isVisible() for c in cards)==2
    assert f'{sum(p["issuer_risk"]>1 for p in PRODUCTS)}款风险等级更高' in shown(view) and '需要权衡' in shown(view)
    next(b for b in view.findChildren(QPushButton) if b.text()==f'查看 {len(PRODUCTS)-2} 款其他备选').click();app.processEvents()
    assert sum(c.isVisible() for c in cards)==len(PRODUCTS)


def test_why_button_binds_to_receipt_and_source_link_is_clickable(chat):
    from datetime import date
    from PySide6.QtWidgets import QPushButton, QLabel
    from bankagent.banking.wealth import recommend_products
    from test_wealth import ANSWERS
    view, app = chat
    receipt = snapshot(True)
    receipt['data']['recommendations'] = recommend_products({**ANSWERS, 'priority':'风险优先'}, date(2026,11,30))
    opened = []
    view.wealth_opened.connect(lambda destination, payload: opened.append((destination, payload)))
    view.add_receipt(receipt, '推荐', thread='original')
    buttons = [b for b in view.findChildren(QPushButton) if b.text() == '为什么推荐这款？']
    assert len(buttons) == 2
    buttons[1].click()
    assert opened == [('explain', {'code':'5811323020', 'thread':'original'})]
    view.add_receipt(receipt, '新推荐', thread='original')
    assert not any(b.isEnabled() for b in buttons)
    source = next(p['source'] for p in PRODUCTS if p['code'] == '5811323020')
    view.add_message('assistant', '答复\n条款依据 · 微众银行代销\n[C1] 第24页　产品费用\n' + source)
    app.processEvents()
    assert any(w.openExternalLinks() and source + '#page=24' in w.text() for w in view.findChildren(QLabel))


def test_missing_and_expired_profile_guide_without_recommending_or_writing(chat):
    from PySide6.QtWidgets import QPushButton
    from desktop.preview import PreviewWindow
    view, app = chat; receipt = snapshot(); original = deepcopy(receipt); actions = []
    view.wealth_opened.connect(lambda *args: actions.append(args))
    view.add_turn([('message', {'text': NOTICE}), ('card', {'type': 'result', 'payload': receipt})], PreviewWindow.summarize)
    app.processEvents()
    assert len(view.rows) == 1 and NOTICE not in shown(view)
    assert all(p['code'] not in shown(view) for p in PRODUCTS)
    view.findChild(QPushButton, 'wealthChatPrimary').click()
    assert actions == [('interview', {})] and receipt == original
    view.clear()
    view.add_turn([('message', {'text':PreviewWindow.summarize(receipt)}),
                   ('card', {'type':'result', 'payload':receipt})], PreviewWindow.summarize)
    app.processEvents(); assert len(view.rows) == 1  # Offline text is also a duplicate.
    view.clear(); receipt['data']['profile'] = {'expires_on': '2026-10-31'}
    view.add_receipt(receipt, PreviewWindow.summarize(receipt)); app.processEvents()
    assert '问卷已过期' in shown(view)
    assert next(b for b in view.findChildren(QPushButton, 'wealthChatPrimary') if b.isVisible()).text() == '更新我的需求'


def test_screening_reasons_and_amounts_are_receipt_facts(chat):
    from desktop.preview import PreviewWindow
    from PySide6.QtWidgets import QPushButton
    view, app = chat; receipt = snapshot(True)
    receipt['data']['recommendations'] = [dict(product_code=p['code'], eligible=i == 0,
        reasons=['预算与期限通过' if i == 0 else '不符合风险范围']) for i, p in enumerate(PRODUCTS)]
    view.add_receipt(receipt, PreviewWindow.summarize(receipt)); app.processEvents()
    assert '1 款产品' in shown(view) and '不符合风险范围' not in shown(view)
    next(b for b in view.findChildren(QPushButton) if b.text().endswith('款不匹配产品及原因')).click()
    app.processEvents()
    assert shown(view).count('不符合风险范围') == len(PRODUCTS)-1
    actions=[];view.wealth_opened.connect(lambda *args:actions.append(args))
    next(b for b in view.findChildren(QPushButton) if b.text() == '查看产品详情 →').click()
    assert actions == [('product', {'code': PRODUCTS[0]['code']})]
    view.clear(); receipt['operation'] = 'QUERY_WEALTH'
    view.add_receipt(receipt, PreviewWindow.summarize(receipt)); app.processEvents()
    assert '3,700.01' in shown(view) and '0.00' in shown(view)


def test_waiting_cash_and_partial_fill_are_not_presented_as_full_settlement(chat):
    from desktop.preview import PreviewWindow
    view, app = chat
    receipt = dict(operation='ADVANCE_WEALTH_DEMO',status='COMPLETED',data=dict(order=dict(
        order_id='test-order', product_snapshot=PRODUCTS[1], side='SELL', state='WAITING_CASH',
        requested_minor=40000, filled_minor=20000, events=[dict(message='已确认200份，款项待到账。')])) )
    view.add_receipt(receipt, PreviewWindow.summarize(receipt)); app.processEvents()
    assert '部分成交' in shown(view) and '待到账' in shown(view)
    assert '申请赎回 400.00 份' in shown(view) and '已确认 200.00 份' in shown(view)
    assert '已完成' not in shown(view)


def test_clarification_and_failure_are_never_removed(chat):
    from desktop.preview import PreviewWindow
    view, app = chat; receipt = snapshot()
    view.add_turn([('card', {'type':'result', 'payload':receipt}),
                   ('message', {'text':'请问这笔钱多久不用？'}),
                   ('error', {'message':'查询失败，请重试'})], PreviewWindow.summarize)
    app.processEvents()
    assert '请问这笔钱多久不用？' in shown(view) and '查询失败，请重试' in shown(view)
    view.clear(); view.add_turn([('message', {'text':NOTICE})], PreviewWindow.summarize)
    app.processEvents(); assert NOTICE in shown(view)


def test_saved_profile_button_requests_fresh_recommendation(chat):
    from desktop.preview import PreviewWindow
    from PySide6.QtWidgets import QPushButton
    view,app=chat;actions=[]
    view.wealth_opened.connect(lambda *args:actions.append(args))
    receipt=dict(operation='SAVE_WEALTH_PROFILE',status='COMPLETED',
        data=dict(profile=dict(expires_on='2027-11-01')))
    view.add_receipt(receipt,PreviewWindow.summarize(receipt));app.processEvents()
    view.findChild(QPushButton,'wealthChatPrimary').click()
    assert actions==[('recommend',{})]

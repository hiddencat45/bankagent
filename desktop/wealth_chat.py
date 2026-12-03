"""Present trusted receipts; actions navigate or request read-only screening."""
from html import escape
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel
from desktop.client import money
from desktop.contract_reader import local_contract_button
from desktop.wealth_product_card import ProductSummary, ProductRiskNote
from desktop.analysis_views import PlanCharts
from bankagent.banking.wealth import OPERATIONS, STATES
from bankagent.banking.wealth_contracts import redemption_days_label, redemption_slots_label, redemption_exceptions_label
from bankagent.banking.wealth_no_match import GROUPS


STYLE = '''
QWidget#wealthChat {background:white;border:1px solid #dbe7df;border-radius:16px;}
QLabel#wealthChatTitle {font-size:20px;font-weight:600;color:#173f32;}
QLabel#wealthChatBody {font-size:14px;color:#425d50;}
QLabel#wealthChatCaption {font-size:12px;color:#728278;}
QLabel#wealthChatName {font-size:15px;font-weight:600;color:#244e3b;}
QLabel#wealthChatTag {font-size:12px;color:#476957;}
QFrame#wealthChatProduct {background:white;border:1px solid #dfe7e1;border-radius:14px;}
QPushButton#wealthChatPrimary {background:#205d46;color:white;border:0;border-radius:9px;padding:10px 18px;font-size:14px;}
QPushButton#wealthChatPrimary:hover {background:#2d7157;}
QPushButton#wealthChatLink {background:#f6f8f3;color:#355640;border:1px solid #b8c8b9;border-radius:8px;padding:8px 12px;font-size:13px;text-align:left;}
QPushButton#wealthChatLink:hover {background:#e8f0e5;border-color:#78927c;}
QPushButton#wealthChatLink:pressed,QPushButton#wealthChatPrimary:pressed {background:#c9dccb;}
QPushButton#wealthChatLink:disabled,QPushButton#wealthChatPrimary:disabled {color:#858d84;background:#f1f2ef;border:1px solid #d9ded6;}
QPushButton#wealthChatLink[preferenceChoice="true"] {background:#f2f8f4;border:1px solid #b6cebf;border-radius:8px;padding:7px 12px;}
QPushButton#wealthChatLink[preferenceChoice="true"]:disabled {color:#78887e;background:#f5f6f5;border-color:#d9dfdb;}
'''


def render(chat, receipt, thread=None, body=None):
    domain = receipt['operation'] in {'WEALTH_PLAN', 'WEALTH_TERMS'}
    if not domain and (receipt['operation'] not in OPERATIONS or receipt['status'] != 'COMPLETED'):
        return None
    has_reply = body is not None
    if body is None:
        body = chat.bubble('assistant', 'wealthChat')
        body.setContentsMargins(20, 16, 20, 18)
        body.setSpacing(8)
    data, operation = receipt.get('data') or {}, receipt['operation']

    def text(value, style='wealthChatBody', target=body):
        target.addWidget(chat.label(value, style))

    def action(title, destination, payload=None, primary=False, target=body):
        button = QPushButton(title)
        button.setObjectName('wealthChatPrimary' if primary else 'wealthChatLink')
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda: chat.wealth_opened.emit(destination, payload or {}))
        target.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        return button

    if context := data.get('plan_context'):
        from desktop.wealth_plan import condition_text
        view = context.get('view') or ('trial' if context['mode'] == 'trial' else 'current')
        selected = context[view]
        text('资金计划 '+context['plan_id']+' · '+{'trial':'临时试算，当前方案未改变',
             'current':'当前方案', 'previous':'上一方案（历史结果）'}[view], 'wealthChatTitle')
        text(condition_text(selected))
        text('计算基准日 '+str(selected.get('computed_on'))+' · 用户确认的比较金额；未创建订单', 'wealthChatCaption')
        action('查看完整资金计划 →', 'plan', {'context': context})
        charts = PlanCharts()
        charts.set_rows(selected['products'])
        charts.hide()
        toggle = QPushButton('展开费用、持有期与申赎时间轴')
        toggle.setCheckable(True)
        toggle.toggled.connect(charts.setVisible)
        toggle.toggled.connect(chat.fit_bubbles)
        body.addWidget(toggle)
        body.addWidget(charts)
    if domain:
        if operation == 'WEALTH_TERMS':
            if not has_reply:
                body.addWidget(chat.reply_label(data.get('explanation','')))
            text(data['channel']+' · 份额 '+data['product_code']+' · 资料日期 '+data['version'], 'wealthChatCaption')
            evidence = QWidget(); evidence.setObjectName('wealthEvidence')
            evidence_body = QVBoxLayout(evidence); evidence_body.setContentsMargins(0,8,0,0)
            for i, passage in enumerate(data.get('passages', {}).values(),1):
                text(f"[C{i}] {passage['locator']}　{passage['text']}", target=evidence_body)
            link = QLabel('<a href="'+escape(data['source'],quote=True)+'">打开官方条款原文 ↗</a>')
            link.setOpenExternalLinks(True); evidence_body.addWidget(link)
            evidence_body.addWidget(local_contract_button(data['product_code'],data['source'],'',version=data['version']))
            toggle = QPushButton('查看条款依据'); toggle.setObjectName('wealthEvidenceToggle')
            toggle.setCheckable(True); toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle.toggled.connect(evidence.setVisible)
            toggle.toggled.connect(lambda checked: toggle.setText('收起条款依据' if checked else '查看条款依据'))
            toggle.toggled.connect(chat.fit_bubbles)
            body.addWidget(toggle,0,Qt.AlignmentFlag.AlignLeft); body.addWidget(evidence); evidence.hide()
            for label, question in (('费用具体怎么算','费用具体怎么算？'),('赎回有什么限制','赎回有什么限制？')):
                button = QPushButton(label); button.setObjectName('productFollowup')
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                prompt = f"{data['channel']}渠道的{data['product_code']}，{question}"
                button.clicked.connect(lambda checked=False,value=prompt:chat.reply_requested.emit(value))
                body.addWidget(button,0,Qt.AlignmentFlag.AlignLeft)
        elif not data.get('plan_context') and not has_reply:
            text(data.get('explanation','请核对比较条件。'))
        return body

    if operation in {'QUERY_WEALTH', 'RECOMMEND_WEALTH'}:
        if data.get('reserve_note'):
            text(data['reserve_note'], 'wealthChatCaption')
        if data.get('purchase_at'):
            text('计划申购 ' + data['purchase_at'].replace('T',' ') + '（北京时间）', 'wealthChatCaption')
        if data.get('redeem_slots'):
            text(f"可提交普通赎回的时间：{redemption_slots_label(data['redeem_slots'])}（北京时间）", 'wealthChatCaption')
        elif data.get('redeem_time'):
            days = redemption_days_label(data.get('redeem_days'))
            text(f"可提交普通赎回的时间：{days} {data['redeem_time']}（北京时间）", 'wealthChatCaption')
        if data.get('redeem_exceptions'):
            text('单日赎回安排：' + redemption_exceptions_label(data['redeem_exceptions']), 'wealthChatCaption')
        valid = data.get('profile_valid', False) or bool(data.get('request_answers'))
        if operation == 'RECOMMEND_WEALTH' and not valid:
            expired = bool(data.get('profile'))
            text('先更新一下你的理财需求' if expired else '先了解你的需求，再帮你挑选', 'wealthChatTitle')
            text('之前的问卷已过期。请确认资金安排和风险偏好是否有变化。' if expired else
                 '聊聊准备投入的金额、用钱时间和亏损接受程度。\n每次一两个问题，最后由你核对确认。')
            action('更新我的需求' if expired else '开始对话了解需求', 'interview', primary=True)
            action('用表单填写或修改 →', 'profile')
            action('先浏览产品资料 →', 'products')
        elif operation == 'RECOMMEND_WEALTH' and data.get('preference_question'):
            text('先选这次的比较偏好', 'wealthChatTitle')
            text(data['preference_question']['text'])
            choices = QHBoxLayout()
            body.addLayout(choices)
            for choice in ('费用优先', '流动性优先', '综合比较'):
                button = action(choice, 'preference', {'choice':choice, 'thread':thread}, target=choices)
                button.setProperty('preferenceChoice', True)
                button.setProperty('recommendationThread', thread)
            choices.addStretch()
        elif operation == 'RECOMMEND_WEALTH' and data.get('no_match'):
            report = data['no_match']
            answers = data.get('request_answers') or data['profile']['answers']
            text('当前条件下，0 款符合条件', 'wealthChatTitle')
            timing = f" · 普通赎回须在 {answers['need_on']} 前到账" if answers['liquidity']=='固定日期' and answers.get('need_on') else ''
            text(f"预算 ¥{money(answers['budget_minor'])}{timing} · {answers['priority']}", 'wealthChatCaption')
            for key, members in report['groups'].items():
                if not members:
                    continue
                text(f"{GROUPS[key]}（{len(members)}款）", 'wealthChatName')
                text('、'.join(member['name'] for member in members))
                detail = QWidget()
                detail_layout = QVBoxLayout(detail)
                for member in members:
                    text(member['name'] + '：' + '；'.join(member['reasons']), target=detail_layout)
                    action('查看' + member['name'] + '条款 →', 'product', {'code':member['code']}, target=detail_layout)
                detail.setVisible(False)
                toggle = QPushButton('查看逐款原因')
                toggle.setObjectName('wealthChatLink')
                toggle.setCheckable(True)
                toggle.toggled.connect(detail.setVisible)
                toggle.toggled.connect(lambda: QTimer.singleShot(0,chat.fit_bubbles))
                body.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
                body.addWidget(detail)
            if answers['liquidity']=='固定日期' and '调整用钱日期' in report['choices']:
                button = action('查看最早可用日期', 'adjust', {'choice':'最早几号能用上这笔钱', 'thread':thread})
                button.setProperty('recommendationThread', thread)
            for choice in report['choices']:
                button = action(choice, 'adjust', {'choice':choice, 'thread':thread})
                button.setProperty('recommendationThread', thread)
        elif operation == 'RECOMMEND_WEALTH':
            if a := data.get('request_answers'):
                timing = a['need_on']+' 用钱' if a['liquidity']=='固定日期' else a['liquidity']
                text(f"本次预算 ¥{money(a['budget_minor'])} · {timing} · {a['priority']}", 'wealthChatCaption')
            matches = {r['product_code']: r for r in data['recommendations']}
            count = sum(bool(r['eligible']) for r in matches.values())
            recommended=sum(bool(r.get('recommendation_rank')) for r in matches.values())
            legacy=bool(matches) and not any('recommendation_rank' in r for r in matches.values())
            review=sum(r.get('match_status')=='review' for r in matches.values())
            text(f'{count} 款产品通过初筛，请刷新获取推荐' if legacy else f'为你优先推荐 {recommended} 款产品' if recommended else '还需要补充条件，暂不能确认匹配' if review else '目前没有符合你需求的产品', 'wealthChatTitle')
            text(f"从 {len(data['products'])} 款产品中比较 · {count} 款通过初筛 · {review} 款待补充或核实 · {len(matches)-count-review} 款不匹配", 'wealthChatCaption')
            if data.get('needs_deadline'):
                text('用钱日期 '+data['needs_deadline']+' · '+('个人分析基准日 '+data['day'] if data.get('plan_context') else '以当前模拟日期计算剩余时间'),'wealthChatCaption')
            text('以下是按你的需求选出的优先项；列出推荐理由和取舍，其他合格产品可展开比较。' if recommended else '可以查看排除理由，或更新实际需求；不必为了购买而改变答案。')
            excluded=QWidget();excluded_box=QVBoxLayout(excluded);excluded_box.setContentsMargins(0,0,0,0);excluded_box.setSpacing(8)
            alternatives=QWidget();alternatives_box=QVBoxLayout(alternatives);alternatives_box.setContentsMargins(0,0,0,0);alternatives_box.setSpacing(8)
            products={p['code']:p for p in data['products']}
            for result in data['recommendations']:
                product=products[result['product_code']]
                card = QFrame(); card.setObjectName('wealthChatProduct')
                content = QVBoxLayout(card); content.setContentsMargins(20, 18, 20, 14); content.setSpacing(10)
                if result.get('recommendation_rank'):
                    text(f"推荐 {result['recommendation_rank']} · {result['recommendation_label']}",'wealthChatTag',content)
                    why = action('为什么推荐这款？', 'explain', {'code':product['code'], 'thread':thread}, target=content)
                    why.setProperty('recommendationThread', thread)
                content.addWidget(ProductSummary(product))
                group=result.get('comparison_group','通过初筛' if result['eligible'] else '暂不匹配')
                if result.get('recommendation_reasons'):
                    text('推荐理由' if result.get('recommendation_rank') else '备选说明','wealthChatName',content)
                    for reason in result['recommendation_reasons']:text(reason,target=content)
                    sources = result.get('ranking_sources') or []
                    if sources:
                        detail = QWidget()
                        evidence = QVBoxLayout(detail)
                        evidence.setContentsMargins(0, 0, 0, 0)
                        for doc in sources:
                            link = QLabel('<a href="' + escape(doc['source'], quote=True) + '">' +
                                          escape(doc['name']) + ' · 官方原文 ↗</a>')
                            link.setOpenExternalLinks(True)
                            evidence.addWidget(link)
                            if doc.get('code'):
                                locator = doc['terms'][0][0] if doc['terms'] else ''
                                evidence.addWidget(local_contract_button(doc['code'],doc['source'],locator,version=doc.get('version')))
                            for locator, passage in doc['terms']:
                                text(locator + '　' + passage, 'wealthChatCaption', evidence)
                        show = QPushButton('查看排序所依据的条款')
                        show.setCheckable(True)
                        show.toggled.connect(detail.setVisible)
                        show.toggled.connect(lambda: QTimer.singleShot(0, chat.fit_bubbles))
                        content.addWidget(show)
                        content.addWidget(detail)
                        detail.hide()
                    for tradeoff in result.get('tradeoffs',[]):text('需要权衡 · '+tradeoff,'wealthChatCaption',content)
                else:text(group+' · '+('通过初筛 · ' if result['eligible'] else '')+'；'.join(result['reasons']), target=content)
                if result.get('notes') and not result.get('recommendation_rank'):text('；'.join(result['notes']),'wealthChatCaption',content)
                risk=ProductRiskNote()
                risk.geometryChanged.connect(lambda:QTimer.singleShot(0,chat.fit_bubbles))
                content.addWidget(risk)
                action('查看产品详情 →', 'product', {'code': product['code']}, target=content)
                target=alternatives_box if group=='其他备选' else excluded_box if group in {'不匹配','暂不匹配'} else body
                target.addWidget(card)
            if alternatives_box.count():
                alternative_toggle=QPushButton(f'查看 {alternatives_box.count()} 款其他备选')
                alternative_toggle.setObjectName('wealthChatLink');alternative_toggle.setCheckable(True)
                alternatives.hide()
                def expand_alternatives(checked):
                    alternatives.setVisible(checked);QTimer.singleShot(0,chat.fit_bubbles)
                alternative_toggle.toggled.connect(expand_alternatives);body.addWidget(alternative_toggle);body.addWidget(alternatives)
            else:alternatives.deleteLater()
            if excluded_box.count():
                toggle=QPushButton(f'查看 {excluded_box.count()} 款不匹配产品及原因')
                toggle.setObjectName('wealthChatLink');toggle.setCheckable(True);toggle.setChecked(not count)
                def expand(checked):
                    excluded.setVisible(checked)
                    toggle.setText('收起不匹配产品' if checked else f'查看 {excluded_box.count()} 款不匹配产品及原因')
                    QTimer.singleShot(0,chat.fit_bubbles)
                toggle.toggled.connect(expand);body.addWidget(toggle);body.addWidget(excluded);expand(not count)
            else:excluded.deleteLater()
            action('通过对话补充或修改需求 →','interview')
            action('用表单修改需求 →','profile')
            action('查看产品与匹配结果', 'products', primary=True)
        else:
            text('你的模拟理财账户', 'wealthChatTitle')
            metrics = QHBoxLayout(); metrics.setSpacing(24)
            for name, key in [('可用资金', 'available_minor'), ('模拟持仓', 'holdings_minor')]:
                column = QVBoxLayout(); column.setSpacing(4); text(name, 'wealthChatCaption', column)
                text('¥ ' + money(data[key]), 'wealthChatTitle', column); metrics.addLayout(column)
            body.addLayout(metrics)
            text(f"申购冻结 ¥ {money(data['frozen_minor'])}  ·  赎回待到账 ¥ {money(data['waiting_minor'])}", 'wealthChatCaption')
            text('演示日期 ' + data['day'], 'wealthChatCaption')
            action('浏览产品与条款 →', 'products', primary=True)
            action('查看持仓与订单 →', 'holdings')
        text('仅模拟需求筛选 · 非保本 · 非银行正式风险测评', 'wealthChatCaption')
        if valid:
            text('真实渠道在售、最终评级、优惠费率及到账安排待核实。', 'wealthChatCaption')
    elif 'order' in data:
        order = data['order']; partial = 0 < order['filled_minor'] < order['requested_minor']
        text(STATES[order['state']] + (' · 部分成交' if partial else ''), 'wealthChatTitle')
        text(order['product_snapshot']['short_name'], 'wealthChatName')
        text(('申请申购 ¥ ' if order['side'] == 'BUY' else '申请赎回 ') + money(order['requested_minor']) + ('' if order['side'] == 'BUY' else ' 份'))
        text('已确认 ' + money(order['filled_minor']) + ' 份', 'wealthChatBody')
        text(order['events'][-1]['message'])
        text('模拟订单 · ' + order['order_id'], 'wealthChatCaption')
        action('查看订单进度 →', 'order', {'order_id': order['order_id']}, primary=True)
    elif operation == 'SAVE_WEALTH_PROFILE':
        text('你的理财需求已保存', 'wealthChatTitle')
        text('现在可以比较产品的匹配理由。保存问卷不会购买任何产品。')
        action('查看匹配产品 →', 'recommend', primary=True)
        text('仅模拟需求筛选，有效期至 ' + data['profile']['expires_on'], 'wealthChatCaption')
    else:
        text('演示日期已更新', 'wealthChatTitle')
        text(data['day'] + ' · 尚未自动提交或确认订单。')
        action('查看订单记录 →', 'orders')
    return body

"""User journeys which previously produced a wrong product, date or budget."""
from datetime import date, datetime, time

import pytest
from fastapi.testclient import TestClient

from bankagent.agent.agent_security import SG_TZ
from bankagent.api.server import create_app
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import assess_deadline
from test_api_http import chat, login, result
from test_bank_forms import form
from test_statement_history import batch, row
from test_wealth import FIELDS, confirm
from test_wealth_request import client, message


def recommendation(api, opening='我有两万块，12月15日要用，费用尽量低'):
    auth = login(api)
    confirm(api, auth, form(api, auth, 'SAVE_WEALTH_PROFILE', **{**FIELDS, 'early_redemption':'可以'}))
    first = chat(api, auth, message=opening)
    thread = first[0][1]['thread_id']
    return first, lambda text: chat(api, auth, thread_id=thread, message=text)


def test_everyday_queries_and_declining_recommendations(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        for statement in ('我有两万元，下个月要用', '预留3000元'):
            opening = chat(api, auth, message=statement)
            assert '做什么' in message(opening)
            assert '理财' not in message(opening)
        first = chat(api, auth, message='我有两万块，下个月要用，费用尽量低')
        thread = first[0][1]['thread_id']
        ask = lambda text: chat(api, auth, thread_id=thread, message=text)
        assert '哪一天' in message(first) or '几号' in message(first)
        assert result(ask('我不想理财，只想查余额'))['operation'] == 'GET_BALANCE'
        assert ask('12月15日')[-1][1]['status'] == 'REJECTED'
        assert result(ask('我不想理财，只想看账单'))['operation'] == 'QUERY_BILLS'
        assert result(ask('查看理财产品'))['operation'] == 'QUERY_WEALTH'
        assert '先填写' not in message(ask('查看理财产品'))
        assert '已停止' in message(ask('不要再给我推荐理财了'))
        restarted = message(ask('我有两万块，下个月要用，费用尽量低'))
        assert '哪一天' in restarted or '几号' in restarted
        assert api.get('/bank/wealth', headers=auth).json()['data']['profile'] is None


def test_compare_and_query_exact_share(tmp_path):
    with client(tmp_path) as api:
        first, ask = recommendation(api)
        picks = [r['product_code'] for r in result(first)['data']['recommendations'] if r['recommendation_rank']]
        answer = message(ask('第一款和第二款费用差多少？'))
        assert len(picks) == 2 and all(code in answer for code in picks)
        assert '0.05 个百分点' in answer and '[P1]' in answer and '[C1]' in answer
        ask('为什么推荐第一款？')
        friday = message(ask('周五赎回，周末能用吗？'))
        assert '当周周末不能' in friday and picks[0] in friday and '条款依据' in friday
        for text in ('第一款最早几号能用钱？','这款最早几号能用钱？'):
            view = message(ask(text))
            assert '最早可安排 2026-12-15' in view and picks[1] not in view
        ask('保持原日期')
        for text in ('余额宝的费率是多少？','国债的风险有多大？','余额宝费率低吗？',picks[0]+'0的费率是多少？','我说的是余额宝，为什么是这个费用？'):
            ask('为什么推荐第一款？')
            reply = message(ask(text))
            assert '核对' in reply and picks[0] not in reply and '条款依据 ·' not in reply


def test_preference_after_balance_and_deadline_update(tmp_path):
    with client(tmp_path) as api:
        first, ask = recommendation(api, '预算5000元，12月7日要用，费用尽量低')
        before = result(first)['data']
        assert result(ask('查询余额'))['operation'] == 'GET_BALANCE'
        for text, preference in (('改成流动性优先','流动性优先'),('风险越低越好','风险优先')):
            after = result(ask(text))['data']
            assert after['request_answers']['budget_minor'] == 500000
            assert after['needs_deadline'] == before['needs_deadline'] and after['ranking_priority'] == preference
        urgent = result(ask('我明天就要用钱'))['data']
        assert urgent['needs_deadline'] == '2026-12-01' and not any(r['eligible'] for r in urgent['recommendations'])


@pytest.mark.parametrize('change', ['不能接受本金亏损','我有还款压力','我这笔钱是借来的'])
def test_new_risk_condition_invalidates_old_ranks(tmp_path, change):
    with client(tmp_path) as api:
        _, ask = recommendation(api)
        ask('为什么推荐第一款？')
        changed = result(ask(change))['data']
        assert not any(r['eligible'] or r['recommendation_rank'] for r in changed['recommendations'])
        assert '没有该推荐名次' in message(ask('为什么推荐第一款？'))


def test_exact_reserve_and_negated_conditions_can_be_changed(tmp_path):
    with client(tmp_path) as api:
        _, ask = recommendation(api)
        for text, amount in [('预留3000元',1700000),('预留改成1000元',1900000),('不用预留',2000000)]:
            assert result(ask(text))['data']['request_answers']['budget_minor'] == amount
        assert '你要求当天到账' in message(ask('必须当天到账'))
        for text in ('不要求当天到账','不是必须当天到账','不一定要当天到账'):
            data = result(ask(text))['data']
            assert data['needs_deadline'] == '2026-12-15' and any(r['eligible'] for r in data['recommendations'])


def test_early_redemption_help_and_adverse_quick_reply(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        first = chat(api, auth, message='我有两万块，12月15日要用，费用尽量低')
        def ask(text):
            return message(chat(api, auth, thread_id=first[0][1]['thread_id'], message=text))
        assert '提前办理赎回' in message(first)
        assert '等待确认和到账' in ask('想先了解赎回规则')
        assert '备用金' in ask('可以提前赎回')
        ask('已经扣除并预留')
        ask('没有借款，也没有还款压力')
        ask('可以接受小幅亏损')
        assert '会影响日常生活' in ask('尚不了解，也没买过')
        assert '不建议' in ask('会影响')


def test_elapsed_intraday_purchase_and_late_confirmation(tmp_path):
    now = [datetime(2026,11,30,16,35,tzinfo=SG_TZ)]
    with TestClient(create_app(demo=True,database_path=tmp_path/'clock.db',clock=lambda:now[0]),
                    base_url='http://localhost') as api:
        _, ask = recommendation(api)
        for text in ('我今天15:59能买','我今天15:59能买，周五16:30有空赎回'):
            frames = ask(text)
            assert '时刻已过' in message(frames) and not any(k == 'card' for k,_ in frames)
        assert '16:40' in message(ask('我今天16:40能买'))
        ask('选2026-12-15')
        now[0] = now[0].replace(minute=45)
        assert '时刻已过' in message(ask('确认'))


def test_cross_year_preserves_verified_friday():
    product = PRODUCT_BY_CODE['5811224149']
    def check(end, days):
        return assess_deadline(product,date(2026,11,30),end,redeem_time=time(16,30),redeem_days=days)
    assert check(date(2027,1,1),['周五'])[0] == 'matched'
    status, why = check(date(2027,1,4),['周五'])
    assert status == 'matched' and '跨年后' in why and '2026-12-' in why
    assert check(date(2027,1,4),['2027-01-01'])[0] == 'review'
    assert '跨年后' not in check(date(2027,1,4),['2026-12-18'])[1]


def test_statement_correction_requires_fresh_confirmation(tmp_path):
    with client(tmp_path) as api:
        url = '/bank/external/budget-statement'
        auth = login(api)
        def ingest(data):
            response = api.post(url+'/import',headers=auth,json=data)
            response.raise_for_status()
            return response.json()
        order = row('CSV-2',-5000,'超市')
        credit = row('R',400,'回款')
        ingest(batch(order,credit))
        link = batch(row('CSV-2',-2000,'书',generated_id=True),{**credit,'original_id':'CSV-2','kind':'退款'})
        review = ingest(link)['corrections'][0]
        assert review['before'] == [None,None] and review['after'] == ['退款','CSV-2']
        assert len(api.get(url,headers=auth).json()['entries']) == 2
        assert ingest({**link,'corrections':{'R':'stale'}})['corrections'] == [review]
        corrected = ingest({**link,'corrections':{'R':review['token']}})
        assert corrected['corrected'] == corrected['added'] == 1
        assert corrected['report']['refund'] == 400
        adjust = batch({**credit,'original_id':'CSV-2','kind':'已收分摊'})
        another = ingest(adjust)['corrections'][0]
        assert another['token'] != review['token']
        revised = ingest({**adjust, 'corrections':{'R':another['token']}})
        assert revised['report']['refund'] == 0 and revised['report']['shared'] == 400
        assert ingest(link)['report'] == revised['report']


def test_future_cash_and_selected_budget(tmp_path,monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.travel import TravelDialog
    qt = QApplication.instance() or QApplication([])
    with client(tmp_path) as api:
        auth = login(api)
        data = batch(row('B',-2000,'早餐'),{**row('S',1000000,'工资'),'date':'2026-12-31'})
        report = api.post('/bank/external/budget-statement/import',headers=auth,json=data).json()['report']
        assert report['change_minor'] == 998000 and report['available_change_minor'] == -2000
        class Reader:
            def travel(self):
                return report
        dialog = TravelDialog(Reader())
        dialog.show()
        qt.processEvents()
        assert dialog.done_button.isDefault() and not dialog.confirm.isVisible()
        dialog.confirm_budget()
        assert dialog.confirmed_minor is None
        dialog.done_button.click()
        assert dialog.result() == dialog.DialogCode.Accepted and dialog.confirmed_minor is None
        dialog = TravelDialog(Reader())
        dialog.budget_toggle.click()
        dialog.opening.setValue(1000)
        assert dialog.budget.value() == 0 and dialog.budget.maximum() == 980 and '1 笔未来流水' in dialog.summary.text()
        dialog.budget.setValue(500)
        dialog.opening.setValue(1100)
        dialog.display(report)
        assert dialog.budget.value() == 500
        dialog.confirm_budget()
        assert dialog.confirmed_minor == 50000
        dialog.close()
        qt.processEvents()


def test_pdf_range_opens_at_first_cited_page(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication, QLabel
    from bankagent.banking.wealth_contracts import CONTRACTS
    from desktop.chat import ChatView
    app = QApplication.instance() or QApplication([])
    view = ChatView()
    urls = [doc['source'] for doc in CONTRACTS.values() if doc['source'].lower().endswith('.pdf')][:2]
    view.add_message('assistant', '\n'.join(['请核对两款产品。','条款依据 · 第一份合同','[C1] 第22–23页　赎回规则',
                     '对照条款 · 第二份合同','[P1] 第20、21页　费用规则','对照原文　'+urls[1],urls[0]]))
    links = [label.text() for label in view.findChildren(QLabel)]
    assert any(urls[0]+'#page=22' in link for link in links)
    assert any(urls[1]+'#page=20' in link for link in links)
    view.close()
    app.processEvents()

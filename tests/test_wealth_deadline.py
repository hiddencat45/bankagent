from datetime import date

from bankagent.banking.wealth import PRODUCT_BY_CODE, anchored_answers, recommend_products, screen
from bankagent.banking.wealth_contracts import assess_deadline, lookup_terms, ordinary_cash_window
from test_wealth import ANSWERS


START = date(2026, 11, 30)
BOCOM = PRODUCT_BY_CODE['5811225439']
BOB = PRODUCT_BY_CODE['YJ01251202A']


def profile(deadline):
    return {**ANSWERS, 'budget_minor': 1000000, 'free_cash_minor': 1000000,
            'liquidity': '固定日期', 'need_on': deadline, 'early_redemption': '可以',
            'priority': '流动性优先', 'loss': '接受小幅亏损'}


def test_two_seven_day_products_differ_at_the_normal_entry_point(original_wealth_catalog):
    status, detail = assess_deadline(BOB, START, date(2026,12,9))
    assert status == 'excluded' and '2026-12-09 才确认赎回' in detail
    tight = profile('2026-12-11')
    # Preserve the original simulated-order clock as a reproducible baseline.
    for product in (BOCOM, BOB):
        baseline = screen(product, tight, START)
        assert baseline['eligible'] and baseline['simulated_earliest_cash_date'] == '2026-12-10'
    rows = {r['product_code']: r for r in recommend_products(tight, START)}
    assert rows[BOCOM['code']]['match_status'] == rows[BOB['code']]['match_status'] == 'review'
    assert '2026-12-14' in rows[BOCOM['code']]['pending_reasons'][0]
    assert '代销机构' in rows[BOB['code']]['pending_reasons'][0]
    assert rows['5811225237']['match_status'] == 'excluded'
    relaxed = recommend_products(profile('2026-12-15'), START)
    assert [r['product_code'] for r in relaxed if r['recommendation_rank']] == ['5811323020', BOCOM['code']]
    reason = ' '.join(relaxed[1]['recommendation_reasons'])
    assert '第21页' in reason and '2026-12-11 或 2026-12-14' in reason
    assert not any(r['eligible'] for r in recommend_products({**profile('2026-12-15'), 'loss':'不能亏损'}, START))


def test_holidays_missing_versions_and_market_calendar_boundaries():
    # Sept 24 before/after cutoff, then Mid-Autumn and the National Day closure.
    status, detail = assess_deadline(BOCOM, date(2026, 9, 24), date(2026, 10, 13))
    assert status == 'review' and '2026-10-13' in detail
    assert assess_deadline(BOCOM, date(2026, 12, 29), date(2027, 1, 20))[0] == 'review'
    assert assess_deadline(BOCOM, START, START)[0] == 'excluded'
    for unknown in ({**BOCOM, 'source': 'https://example.org/new.pdf'}, {**BOCOM, 'code': 'other-share'}):
        assert assess_deadline(unknown, START, date(2026, 12, 15))[0] == 'review'
        assert '尚待核实' in lookup_terms(unknown, '到账')


def test_terms_answer_is_scoped_to_the_selected_share_and_topic():
    question = '我周五赎回，周末能用钱吗？'
    assert '周末已经到账' in lookup_terms(BOCOM, question)
    assert '第14页' in lookup_terms(BOB, question) and '两个工作日内到账' not in lookup_terms(BOB, question)
    assert '第17、20页' in lookup_terms(BOCOM, '最低持有期')
    assert '当前可查询' in lookup_terms(BOCOM, '净值多少')


def test_legacy_relative_horizon_cannot_substitute_for_an_explicit_spending_date():
    answers = profile('2026-12-15')
    del answers['need_on']
    saved = dict(answers=answers, recorded_at='2026-11-30T09:00:00')
    restored = anchored_answers(saved)
    assert 'need_on' not in restored
    rows = recommend_products(restored, START)
    assert not any(r['eligible'] for r in rows)
    assert any('请明确用钱日期' in r['pending_reasons'] for r in rows)


def test_projected_dates_are_exact_thresholds_for_screening():
    from datetime import timedelta
    from bankagent.banking.wealth import PRODUCTS
    for start in (START, date(2026,9,24), date(2026,11,28), date(2026,12,29)):
        for p in PRODUCTS:
            window = ordinary_cash_window(p, start)
            if window.spend_on is None:
                assert window.unknown
                continue
            assert window.before_cutoff.cash_by <= window.after_cutoff.cash_by
            assert assess_deadline(p,start,window.spend_on)[0]=='matched'
            assert assess_deadline(p,start,window.spend_on-timedelta(days=1))[0]!='matched'
            if start.weekday()==5:
                assert window.before_cutoff==window.after_cutoff
    cash = ordinary_cash_window(PRODUCT_BY_CODE['5811323020'], START)
    assert cash.before_cutoff.cash_by==date(2026,12,3) and cash.after_cutoff.cash_by==date(2026,12,4)
    assert cash.spend_on==date(2026,12,5)
    assert ordinary_cash_window(BOB,START).spend_on is None
    assert ordinary_cash_window({**BOCOM,'source':'unknown'},START).spend_on is None


def test_subscription_cutoff_controls_both_the_preview_and_the_screen():
    from datetime import time, timedelta
    cash = PRODUCT_BY_CODE['5811323020']
    for product, before, cutoff, early_day, late_day in (
            (cash,time(15,59),time(16,0),date(2026,12,4),date(2026,12,5)),
            (BOCOM,time(16,59),time(17,0),date(2026,12,12),date(2026,12,15))):
        for clock, expected in ((before,early_day),(cutoff,late_day)):
            window = ordinary_cash_window(product,START,clock)
            assert window.spend_on==expected and window.before_cutoff==window.after_cutoff
            assert window.after_cutoff.cash_by==expected-timedelta(days=1)
            assert assess_deadline(product,START,expected,clock)[0]=='matched'
            assert assess_deadline(product,START,expected-timedelta(days=1),clock)[0]!='matched'
        assert '顺延' in ordinary_cash_window(product,START,cutoff).cutoff_note
    for day in (date(2026,11,28),date(2026,10,1)):
        for clock in (time(9),time(20)):
            window = ordinary_cash_window(BOCOM,day,clock)
            assert '休市' in window.cutoff_note and window.after_cutoff.application>day
    for code in ('2119987003A','YJ01251202A'):
        window = ordinary_cash_window(PRODUCT_BY_CODE[code],START,time(16,30))
        assert '截止时间待核实' in window.cutoff_note and window.spend_on is None
    long = ordinary_cash_window(PRODUCT_BY_CODE['5811223109'],START,time(16,30))
    assert '赶上 17:00' in long.cutoff_note and long.spend_on is None and '交易日历' in long.unknown
    boundary = ordinary_cash_window(cash,date(2026,12,31),time(16))
    assert '下一开放日待核实' in boundary.cutoff_note and boundary.spend_on is None
    assert assess_deadline(BOB,START,date(2026,12,9),time(16,30))[0]=='excluded'

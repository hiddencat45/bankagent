"""Numeric provenance, snapshot isolation and native signed chart behavior."""
from copy import deepcopy
from datetime import date, time

import pytest

from bankagent.banking.statement_analysis import analyze, Filters
from bankagent.banking.statement_files import parse_file
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking.wealth_contracts import assess_deadline, ordinary_cash_window
from bankagent.banking.wealth_timeline import build_timeline
from test_personal_statements import CSV


@pytest.mark.parametrize('filters', [
    Filters(limit=1), Filters(start=date(2026, 10, 4), end=date(2026, 10, 8), limit=1),
    Filters(categories=['住宿'], limit=1), Filters(merchant='不存在'),
    Filters(start=date(2020, 1, 1), end=date(2026, 12, 31), limit=1),
])
def test_trend_aggregates_full_filtered_rows_and_preserves_totals(filters):
    rows = parse_file('wechat.csv', CSV)['rows']
    result = analyze(3, rows, filters, date(2026, 10, 8))
    trend = result['cash_trend']
    points = trend['points']
    assert len(points) <= 62
    assert points[0]['start'] == result['start'] and points[-1]['end'] == result['end']
    for field in ('count', 'inflow_minor', 'outflow_minor', 'cash_change_minor', 'net_expense_minor'):
        assert sum(p[field] for p in points) == result[field]
        assert all(isinstance(p[field], int) for p in points)
    if filters.start == date(2026, 10, 4):
        assert points[0]['net_expense_minor'] == -10000
        assert [p['count'] for p in points[1:]] == [0, 0, 0, 0]


def test_user_confirmed_transfer_does_not_change_cash_flow():
    rows = parse_file('wechat.csv', CSV)['rows']
    transfer = next(r for r in rows if r['kind'] == 'TRANSFER')
    before = analyze(1, rows, Filters(), date(2026, 10, 8))
    transfer['expense_confirmed'] = True
    after = analyze(2, rows, Filters(), date(2026, 10, 8))
    assert after['cash_trend']['points'][-1]['net_expense_minor'] == 10000
    assert after['cash_change_minor'] == before['cash_change_minor']
    assert after['net_expense_minor'] - before['net_expense_minor'] == 20000


@pytest.mark.parametrize('clock', [time(14, 30), time(15), time(16, 30), None])
def test_timeline_dates_match_existing_contract_calculation(clock):
    product = PRODUCT_BY_CODE['5811225439']
    day, deadline = date(2026, 11, 30), date(2026, 12, 20)
    result = build_timeline(product, day, deadline, assess_deadline(product, day, deadline, clock), clock)
    existing = ordinary_cash_window(product, day, clock)
    assert result['unknown'] == ''
    for data, path in zip(result['paths'], [existing.before_cutoff, existing.after_cutoff]):
        nodes = {n['key']: n['date'] for n in data['nodes']}
        assert nodes['cash_by'] == str(path.cash_by)
        assert nodes['redemption'] == str(path.redemption)
        assert nodes['application'] == str(path.application)
    assert result['source'] == product['source']


def test_latest_redemption_respects_each_time_slot_and_date_exceptions():
    product = PRODUCT_BY_CODE['5811225439']
    day, deadline = date(2026, 11, 30), date(2026, 12, 12)
    slots = [{'day': '周二', 'time': '14:30'}, {'day': '周五', 'time': '16:30'}]
    args = dict(purchase_time=time(16, 30), redeem_slots=slots)
    assessment = assess_deadline(product, day, deadline, **args)
    result = build_timeline(product, day, deadline, assessment, **args)
    last = result['paths'][-1]
    nodes = {n['key']: n for n in last['nodes']}
    assert '最后' in last['label']
    assert nodes['redemption']['date'] == '2026-12-08' and '14:30' in nodes['redemption']['label']
    assert nodes['cash_by']['date'] == '2026-12-11'
    assert last['spend_on'] == '2026-12-12'
    args['redeem_exceptions'] = {'2026-12-08': None}
    changed = build_timeline(product, day, deadline, assess_deadline(product, day, deadline, **args), **args)
    assert changed['status'] != 'matched'
    assert not any('最后' in p['label'] for p in changed['paths'])


@pytest.mark.parametrize('code,day,deadline', [
    ('YJ01251202A', date(2026, 11, 30), date(2026, 12, 20)),
    ('5811225439', date(2026, 12, 29), date(2027, 1, 20)),
])
def test_unverified_cash_or_calendar_never_produces_definite_dates(code, day, deadline):
    product = PRODUCT_BY_CODE[code]
    data = build_timeline(product, day, deadline, assess_deadline(product, day, deadline))
    assert data['unknown'] and data['paths'] == []


def test_native_signed_zero_unknown_bars_and_snapshot_metrics(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.charts import BarChart
    from desktop.analysis_views import PlanCharts
    app = QApplication.instance() or QApplication([])
    chart = BarChart([{'label': label, 'value': value, 'text': str(value)} for label, value in
                      [('消费', 10000), ('退款', -5000), ('零', 0), ('未知', None)]])
    panel = PlanCharts()
    try:
        chart.resize(500, chart.height())
        chart.show()
        app.processEvents()
        chart.grab()
        positive, negative, zero = chart.bar_rects
        assert positive.left() == chart.zero_x and positive.width() > 0
        assert negative.right() == chart.zero_x and negative.width() > 0
        assert zero.width() == 0 and len(chart.bar_rects) == 3
        rows = [{'product_code': '5811225439', 'match_status': 'matched', 'recommendation_rank': 1,
                 'comparison_metrics': {'short_name': '历史样例', 'regular_fee_bps': 32, 'hold_days': 7}}]
        original = deepcopy(rows)
        panel.set_rows(rows)
        assert panel.comparison.chart.rows[0]['value'] == 32  # NOT the current catalog's 52.
        assert '0.32%' in panel.comparison.chart.rows[0]['text']
        panel.comparison.mode.setCurrentIndex(1)
        assert panel.comparison.chart.rows[0]['value'] == 7
        panel.set_rows([{'product_code': '缺少快照资料'}])
        assert panel.comparison.chart.rows[0]['value'] is None
        assert panel.comparison.chart.rows[0]['text'] == '待核实'
        assert panel.timeline.chart.isHidden()
        assert rows == original
    finally:
        for widget in (chart, panel):
            widget.close()
            widget.deleteLater()
        app.processEvents()

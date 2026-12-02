"""Check provenance and missing-share behavior independently of UI styling."""
import json
from pathlib import Path
from desktop.wealth_disclosures import disclosure


def test_rates_and_dates_match_exact_official_share_records():
    records=json.loads((Path(__file__).resolve().parents[1]/
        'docs/evidence/wealth-yields-20261101/official-excerpts.json').read_text(encoding='utf-8'))['records']
    hx,_,bob,jy=[r['fields'] for r in records]
    assert hx['sectionType']=='01'
    assert disclosure(hx['subShareCode'])['value']==hx['yieldYear']
    assert disclosure(hx['subShareCode'])['end'].replace('-','')==hx['endDate']
    assert disclosure(bob['PROD_CODE'])['value']==str(bob['INC'])
    b=disclosure(bob['PROD_CODE'])
    assert b['start'].replace('-','.')+'-'+b['end'].replace('-','.')==bob['INC_PERIOD']
    assert jy['c_agencyno']=='微众银行' and jy['c_interestway']=='0'
    j=disclosure(jy['c_fundcode'])
    assert j['value']+'%'==jy['yieldratio']
    assert j['start'].replace('-','')==jy['d_setupdate']
    assert j['end'].replace('-','')==jy['d_cdate']


def test_other_share_cannot_inherit_return_and_lookup_cannot_mutate_snapshot():
    assert 'value' not in disclosure('2119987003C')
    assert 'value' not in disclosure('YJ01251202')
    result=disclosure('2119987003A');result['value']='999'
    assert disclosure('2119987003A')['value']=='2.01'

def test_expanded_shares_are_bound_to_issuer_records_and_show_the_correct_metric(monkeypatch):
    from collections import Counter
    from decimal import Decimal
    from PySide6.QtWidgets import QApplication, QLabel
    from bankagent.banking.wealth import PRODUCT_BY_CODE
    from bankagent.banking.wealth_contracts import CATALOG_ADDITIONS
    from desktop.wealth_product_card import ProductSummary

    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    snapshot = json.loads((Path(__file__).resolve().parents[1] /
                           'desktop/data/bocom_performance_20261201.json').read_text('utf-8'))
    assert set(snapshot['shares']) == set(CATALOG_ADDITIONS)
    metrics = Counter()
    for code, product in PRODUCT_BY_CODE.items():
        d = disclosure(code)
        card = ProductSummary(product)
        assert card.findChild(QLabel, 'productYield').text() == d['value'] + '%'
        assert card.findChild(QLabel, 'productMetric').text() == d['metric']
        labels = [label.text() for label in card.findChildren(QLabel, 'productDate')]
        assert f"{d['start']} 至 {d['end']}" in labels
        card.deleteLater()
        metrics[d['metric']] += 1
        if code not in CATALOG_ADDITIONS:
            continue
        row = snapshot['shares'][code]
        assert row['c_fundname'] == product['name']
        assert row['c_productcode'] == CATALOG_ADDITIONS[code]['contract']['registration_code']
        assert d['source'].endswith('c_fundcode=' + code) and d['checked'] == snapshot['checked']
        assert d['start'].replace('-', '') == row['d_setupdate']
        assert d['end'].replace('-', '') == row['d_cdate']
        assert d['start'] <= d['end'] <= d['checked']
        if row['fullmonth'] == '1':
            assert d['value'] + '%' == row['yieldratio'] and '成立以来年化收益率' == d['metric']
        else:
            assert 'yieldratio' not in row and '来财按官方净值计算' in labels
            first, last = row['nav_points']
            assert (first['d_cdate'], last['d_cdate']) == (d['start'], d['end'])
            assert Decimal(first['f_netvalue']) == Decimal(first['f_totalnetvalue']) == 1
            assert Decimal(d['value']) == (Decimal(last['f_totalnetvalue']) - 1) * 100
    assert metrics == {'成立以来年化收益率':62, '七日年化收益率':1, '成立以来累计收益率（非年化）':2}
    assert disclosure('5811226841')['value'] == '0.02'
    assert disclosure('5811226856')['value'] == '0.07'
    app.processEvents()

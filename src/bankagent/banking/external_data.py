"""External statement snapshots and read-only issuer disclosures."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from html import unescape
from threading import RLock
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field

BOC = 'https://www.boc.cn/fimarkets/lilv/fd31/'
BOCOM = 'https://www.bocommwm.com/SITE/queryJylcProductDetail.do'
PRODUCT_PAGE = 'https://www.bocommwm.com/BankCommSite/shtml/jylc/cn/2503328/2503403/list.shtml'


class Statement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    external_id: str = Field(min_length=1, max_length=100)
    booked_on: date
    amount_minor: int = Field(strict=True, ge=-10**12, le=10**12)
    currency: str = Field(pattern=r'^(CNY|USD|EUR|GBP)$')
    category: str = Field(default='未分类', min_length=1, max_length=60)
    merchant: str = Field(max_length=100)


class StatementStore:
    def __init__(self, database_path):
        self.path = str(database_path) + '.external.sqlite3' if database_path and str(database_path) != ':memory:' else ':memory:'
        self.lock = RLock()
        self.memory = None

    def _connection(self):
        if self.path == ':memory:':
            if self.memory is None:
                self.memory = sqlite3.connect(':memory:', check_same_thread=False)
            conn = self.memory
        else:
            conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute('''CREATE TABLE IF NOT EXISTS external_statements (
            owner TEXT, account TEXT, source TEXT, external_id TEXT, booked_on TEXT,
            amount_minor INTEGER, currency TEXT, category TEXT, merchant TEXT,
            PRIMARY KEY (owner, account, source, external_id))''')
        return conn

    def travel_snapshot(self, owner, account, trip=None):
        from bankagent.banking.travel import SavedStatement
        report = trip.reconcile() if trip is not None else None
        with self.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('CREATE TABLE IF NOT EXISTS travel_statements '
                                 '(owner TEXT, account TEXT, content TEXT, PRIMARY KEY(owner,account))')
                    if trip is not None:
                        conn.execute('CREATE TABLE IF NOT EXISTS budget_imports '
                                     '(owner TEXT, account TEXT, digest TEXT, PRIMARY KEY(owner, account, digest))')
                        conn.execute('DELETE FROM budget_imports WHERE owner=? AND account=?',(owner, account))
                        conn.execute('INSERT OR REPLACE INTO travel_statements VALUES (?,?,?)',
                                     (owner, account, trip.model_dump_json()))
                    else:
                        row = conn.execute('SELECT content FROM travel_statements WHERE owner=? AND account=?',
                                           (owner, account)).fetchone()
                        if row:
                            report = SavedStatement.model_validate_json(row[0]).reconcile()
            finally:
                if self.memory is None:
                    conn.close()
        return report

    def append_statement(self, owner, account, request):
        from bankagent.banking.statement_import import prepare_import
        from bankagent.banking.travel import SavedStatement
        scope = (owner, account)
        digest = request.digest()
        with self.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    conn.execute('CREATE TABLE IF NOT EXISTS travel_statements '
                                 '(owner TEXT, account TEXT, content TEXT, PRIMARY KEY(owner,account))')
                    conn.execute('CREATE TABLE IF NOT EXISTS budget_imports '
                                 '(owner TEXT, account TEXT, digest TEXT, PRIMARY KEY(owner, account, digest))')
                    record = conn.execute('SELECT content FROM travel_statements WHERE owner=? AND account=?',scope).fetchone()
                    previous = SavedStatement.model_validate_json(record[0]) if record else None
                    if previous and conn.execute('SELECT 1 FROM budget_imports WHERE owner=? AND account=? AND digest=?',
                                                 (*scope, digest)).fetchone():
                        return {'report':previous.reconcile(), 'added':0, 'skipped':len(request.statement.rows)}
                    ledger, result = prepare_import(previous, request, digest)
                    if ledger is not None:
                        conn.execute('INSERT OR REPLACE INTO travel_statements VALUES (?,?,?)',
                                     (*scope, ledger.model_dump_json()))
                        conn.execute('INSERT INTO budget_imports VALUES (?,?,?)', (*scope,digest))
                    return result
            finally:
                if self.memory is None:
                    conn.close()

    def replace(self, owner, account, source, rows):
        if len({r.external_id for r in rows}) != len(rows):
            raise ValueError('同一快照内有重复流水编号。')
        params = [(owner, account, source, r.external_id, r.booked_on.isoformat(),
                   r.amount_minor, r.currency, r.category, r.merchant) for r in rows]
        with self.lock:
            conn = self._connection()
            try:
                with conn:
                    conn.execute('DELETE FROM external_statements WHERE owner=? AND account=? AND source=?',
                                 (owner, account, source))
                    conn.executemany('INSERT INTO external_statements VALUES (?,?,?,?,?,?,?,?,?)', params)
            finally:
                if self.memory is None:
                    conn.close()
        return {'source': source, 'records': len(rows)}

    def query(self, owner, account, start, end, source, currency, category=None):
        if start > end:
            raise ValueError('起始日期晚于截止日期。')
        args = [owner, account, source, currency, start.isoformat(), end.isoformat()]
        scope = 'WHERE owner=? AND account=? AND source=? AND currency=? AND booked_on BETWEEN ? AND ?'
        if category:
            scope += ' AND category=?'
            args.append(category)
        with self.lock:
            conn = self._connection()
            try:
                # Aggregate and detail belong to the same snapshot when another process imports.
                conn.execute('BEGIN')
                totals = conn.execute('''SELECT count(*) AS count,
                    coalesce(sum(max(amount_minor,0)),0) AS income_minor,
                    coalesce(sum(max(-amount_minor,0)),0) AS expense_minor
                    FROM external_statements ''' + scope, args).fetchone()
                rows = conn.execute('SELECT external_id, booked_on, amount_minor, category, merchant '
                                    'FROM external_statements ' + scope +
                                    ' ORDER BY booked_on DESC, external_id LIMIT 50', args).fetchall()
            finally:
                conn.rollback()
                if self.memory is None:
                    conn.close()
        return {**dict(totals), 'source': source, 'currency': currency, 'start': str(start),
                'end': str(end), 'rows': [dict(r) for r in rows], 'detail_limit': 50}


def fetch_text(url, data=None):
    with closing(urlopen(Request(url, data=data), timeout=8)) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('公开披露文件超过预期大小。')
    return raw.decode('utf-8-sig')


def issuer_result(endpoint, fields):
    payload = {'REQ_HEAD': {'TRAN_PROCESS': '', 'TRAN_ID': ''}, 'REQ_BODY': fields}
    form = urlencode({'REQ_MESSAGE': json.dumps(payload, ensure_ascii=False)}).encode()
    body = json.loads(fetch_text(endpoint, form), parse_float=Decimal)
    return body['RSP_BODY']['result']


def product_catalog(keyword='', page=1):
    first = (page - 1) * 15 + 1
    rows = issuer_result(urljoin(BOCOM, 'queryJylcProductInfo.do'), {
        'product': 'personal', 'keyWord': keyword, 'pageStart': first, 'pageEnd': first + 14})
    products = [{'name': row['c_fundname'], 'code': row['c_fundcode'],
                 'disclosed_on': row.get('d_cdate')} for row in rows if str(row.get('isprivate')) == '0']
    return {'issuer': '交银理财', 'page': page, 'page_size': 15, 'products': products,
            'source_url': 'https://www.bocommwm.com/BankCommSite/jylc/cn/Product.html'}


def product_disclosure(code):
    if not re.fullmatch(r'[0-9A-Za-z]{4,32}', code):
        raise ValueError('请输入交银理财份额代码。')
    if not any(p['code'] == code for p in product_catalog(code)['products']):
        raise ValueError('未找到匹配的公开产品。')
    result = issuer_result(BOCOM, {'c_fundcode': code, 'c_productcode': ''})['jylcProductBo']
    if not result or result.get('c_fundcode') != code:
        raise ValueError('发行方没有返回对应产品。')
    published = datetime.strptime(result['d_cdate'], '%Y%m%d').date()
    nav = result.get('f_netvalue')
    record = {'issuer': '交银理财', 'code': code, 'registration_code': result.get('c_productcode'),
              'name': result['c_fundname'], 'currency': result.get('c_moneytype'),
              'as_of': str(published), 'unit_nav': str(nav) if nav is not None else None,
              'source_url': PRODUCT_PAGE + '?' + urlencode({'channelId': '2503328', 'c_fundcode': code})}
    if result.get('c_interestway') == '1' and result.get('f_incomeratio') is not None:
        record['seven_day_annualized_percent'] = str(result['f_incomeratio'])
    return record


def deposit_rates():
    index = fetch_text(BOC)
    match = re.search(r'href=["\'](?:\./)?(\d{6}/t(\d{8})_\d+\.html)["\'][^>]*>\s*人民币存款利率表', index)
    if not match:
        raise ValueError('未找到中国银行人民币存款利率公告。')
    url = urljoin(BOC, match[1])
    rows = re.findall(r'<tr\b[^>]*>(.*?)</tr>', fetch_text(url), re.S | re.I)
    rates = {}
    fixed = False
    for row in rows:
        cells = [unescape(re.sub(r'<[^>]+>', '', c)).strip() for c in
                 re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S | re.I)]
        if len(cells) != 2:
            continue
        label, value = cells
        if '整存整取' in label and '零存' not in label:
            fixed = True
        if '零存整取' in label:
            fixed = False
        if not re.fullmatch(r'\d+(?:\.\d+)?', value):
            continue
        if '活期' in label:
            rates['活期'] = value
        elif fixed and label in {'三个月','半年','一年','二年','三年','五年'}:
            rates['整存整取' + label] = value
    if len(rates) != 7:
        raise ValueError('公告缺少期限或表格格式已变化。')
    return {'issuer': '中国银行', 'currency': 'CNY', 'as_of': str(datetime.strptime(match[2], '%Y%m%d').date()),
            'annual_percent': rates, 'source_url': url}

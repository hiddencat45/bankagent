"""Import a single Plaid Sandbox account into an authenticated local Youdu session."""
import argparse
import json
import os
from datetime import date
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

CATEGORIES = {'FOOD_AND_DRINK': '餐饮', 'TRANSPORTATION': '交通', 'RENT_AND_UTILITIES': '居住',
              'INCOME': '收入', 'GENERAL_MERCHANDISE': '购物', 'ENTERTAINMENT': '娱乐'}


def request_json(url, data, method='POST', token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = Request(url, method=method, headers=headers, data=json.dumps(data).encode())
    try:
        with urlopen(req, timeout=20) as response:
            return json.loads(response.read(), parse_float=Decimal)
    except HTTPError as exc:
        raise ValueError(f'服务返回 HTTP {exc.code}。请核对账户、令牌和日期，稍后重试。') from None


def fetch_snapshot(account, start, end, keys, http=request_json):
    records, seen = [], set()
    offset, total = 0, None
    while total is None or offset < total:
        payload = {**keys, 'start_date': str(start), 'end_date': str(end),
                   'options': {'account_ids': [account], 'count': 500, 'offset': offset}}
        data = http('https://sandbox.plaid.com/transactions/get', payload)
        n = data['total_transactions']
        if not isinstance(n, int) or n < 0 or n > 10000 or (total is not None and n != total):
            raise ValueError('交易总数变化或超出导入范围，请缩短日期范围后重试。')
        total = n
        page = data['transactions']
        if (not page and offset < total) or offset + len(page) > total:
            raise ValueError('外部分页不完整。')
        offset += len(page)
        for row in page:
            ident = row['transaction_id']
            if row['account_id'] != account or ident in seen:
                raise ValueError('分页包含不匹配账户或重复编号。')
            seen.add(ident)
            if row['pending']:
                continue
            cents = -Decimal(str(row['amount'])) * 100
            currency = row.get('iso_currency_code')
            if currency not in ('USD', 'CNY', 'GBP', 'EUR') or cents != cents.to_integral_value():
                raise ValueError('币种或金额精度不受支持。')
            category = (row.get('personal_finance_category') or {}).get('primary') or '未分类'
            records.append({'external_id': ident, 'booked_on': row['date'],
                            'amount_minor': int(cents), 'currency': currency,
                            'category': CATEGORIES.get(category, category),
                            'merchant': row.get('merchant_name') or row.get('name') or ''})
    if not records:
        raise ValueError('所选账户和日期内没有已入账流水，保留原快照。')
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', required=True, type=date.fromisoformat)
    parser.add_argument('--end', required=True, type=date.fromisoformat)
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    if args.start > args.end or not 0 < args.port <= 65535:
        parser.error('请检查日期和端口。')
    try:
        session = os.environ['YOUDU_SESSION_TOKEN']
        keys = {k: os.environ['PLAID_' + k.upper()] for k in ('client_id', 'secret', 'access_token')}
        records = fetch_snapshot(os.environ['PLAID_ACCOUNT_ID'], args.start, args.end, keys)
        result = request_json(f'http://127.0.0.1:{args.port}/bank/external/statements?source=plaid-sandbox',
                              records, method='PUT', token=session)
    except (KeyError, ValueError, URLError, OSError) as exc:
        parser.exit(1, f'同步未完成：{exc}\n')
    print(f'已导入 {result["records"]} 条已入账的沙盒流水。')


if __name__ == '__main__':
    main()

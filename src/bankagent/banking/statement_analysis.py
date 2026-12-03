"""Exact, versioned statement analysis; no model arithmetic or guessed locations."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import re

from pydantic import BaseModel, ConfigDict, Field
from bankagent.banking.statements import public_row, redact


class Filters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    period: str = Field(default='全部', max_length=60)
    start: date | None = None
    end: date | None = None
    categories: list[str] | None = Field(default=None, max_length=15)
    exclude_categories: list[str] = Field(default_factory=list, max_length=15)
    merchant: str | None = Field(default=None, max_length=100)
    keywords: list[str] | None = Field(default=None, max_length=12)
    city: str | None = Field(default=None, max_length=100)
    amount_gt_minor: int | None = Field(default=None, strict=True, ge=0, le=10**12)
    offset: int = Field(default=0, ge=0, le=20000)
    limit: int = Field(default=30, ge=1, le=100)


def date_range(filters, today, rows):
    if filters.start or filters.end:
        if not filters.start or not filters.end or filters.start > filters.end:
            raise ValueError('请同时提供有效的开始和结束日期')
        return filters.start, filters.end
    first = today.replace(day=1)
    period = filters.period
    if period == '全部':
        dates = [date.fromisoformat(r['occurred_at'][:10]) for r in rows]
        return (min(dates), max(dates)) if dates else (today, today)
    if period in ('本月', '这个月'):
        return first, today
    if period in ('上月', '上个月'):
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    if period in ('最近', '近30天'):
        return today-timedelta(days=29), today
    match = re.fullmatch(r'近([1-9]\d{0,2})天', period)
    if match and int(match[1]) <= 366:
        return today-timedelta(days=int(match[1])-1), today
    raise ValueError('时间范围不明确，请提供具体日期或本月、上月、近N天、全部')


def overview(version, rows):
    dates = [r['occurred_at'][:10] for r in rows]
    imports = {}
    for row in rows:
        day = row['occurred_at'][:10]
        batch = imports.setdefault(row['batch_id'],{'id':row['batch_id'],'source':row['source'],
                                                   'start':day,'end':day,'count':0})
        batch['count'] += 1
        batch['start'],batch['end'] = min(day,batch['start']),max(day,batch['end'])
    return {'dataset_version': version, 'count': len(rows), 'start': min(dates) if dates else None,
            'end': max(dates) if dates else None, 'sources': sorted({r['source'] for r in rows}),
            'batches': sorted({r['batch_id'] for r in rows}),
            'imports':list(imports.values()),
            'unknown_category_count': sum(r['category'] == '待确认' for r in rows),
            'scope_note': '仅涵盖已导入账单，不代表完整资产或可投资金额'}


def has_location_clue(row, city):
    """A city in a company name alone does not locate a purchase."""
    text = row['merchant'] + ' ' + row['description']
    local_services = ('酒店', '宾馆', '民宿', '住宿', '地铁', '公交', '高铁', '车站', '机场',
                      '门店', '分店', '餐厅', '餐馆', '超市', '便利店')
    return city.removesuffix('市') in text and any(word in text for word in local_services)


def is_expense(row):
    return row['kind'] == 'EXPENSE' or (row['kind'] == 'TRANSFER' and row['direction'] == 'OUT' and row.get('expense_confirmed',False))


def cash_trend(rows, start, end):
    """Aggregate the entire filtered dataset, independently of detail pagination."""
    span = (end - start).days + 1
    step = 1 if span <= 62 else 7 if span <= 366 else (span + 59) // 60
    points = []
    for offset in range(0, span, step):
        first = start + timedelta(days=offset)
        last = start + timedelta(days=min(span - 1, offset + step - 1))
        points.append({'start': first.isoformat(), 'end': last.isoformat(), 'count': 0,
                       'inflow_minor': 0, 'outflow_minor': 0, 'cash_change_minor': 0,
                       'net_expense_minor': 0})
    for row in rows:
        index = (date.fromisoformat(row['occurred_at'][:10]) - start).days // step
        point = points[index]
        point['count'] += 1
        if row['direction'] == 'IN':
            point['inflow_minor'] += row['amount_minor']
        elif row['direction'] == 'OUT':
            point['outflow_minor'] += row['amount_minor']
        if is_expense(row):
            point['net_expense_minor'] += row['amount_minor']
        elif row['kind'] == 'REFUND' and row.get('refund_of'):
            point['net_expense_minor'] -= row['amount_minor']
    for point in points:
        point['cash_change_minor'] = point['inflow_minor'] - point['outflow_minor']
    return {'bucket_days': step, 'points': points}


def analyze(version, rows, filters, today):
    start, end = date_range(filters, today, rows)
    purchases = {(r['source'], r['source_record_id']): r for r in rows if is_expense(r) and r['source_record_id']}
    merchant_orders = defaultdict(list)
    for row in rows:
        if is_expense(row) and row['merchant_order_id']:
            merchant_orders[(row['source'], row['merchant_order_id'])].append(row)
    prepared, unlinked = [], set()
    linked_totals, originals = defaultdict(int), {}
    for row in rows:
        item = dict(row)
        if item['kind'] == 'REFUND':
            original = purchases.get((row['source'], row['original_id']))
            candidates = merchant_orders.get((row['source'], row['merchant_order_id']), [])
            original = original or (candidates[0] if len(candidates) == 1 else None)
            if original and original['occurred_at'] <= row['occurred_at']:
                item.update(category=original['category'], category_basis='关联原消费：'+original['category_basis'],
                            merchant=original['merchant'], city=original['city'], location_basis=original['location_basis'],
                            refund_of=original['record_id'], search_original=' '.join((original['merchant'],
                            original['description'], original.get('platform_category', ''))))
                linked_totals[original['record_id']] += item['amount_minor']
                originals[original['record_id']] = original['amount_minor']
            else:
                unlinked.add(row['record_id'])
        prepared.append(item)
    for item in prepared:
        original_id = item.get('refund_of')
        if original_id and linked_totals[original_id] > originals[original_id]:
            item.pop('refund_of')
            item['refund_note'] = '关联退款合计超过原消费金额，待核实，未扣减消费'
            unlinked.add(item['record_id'])
    selected = [r for r in prepared if start.isoformat() <= r['occurred_at'][:10] <= end.isoformat()]
    if filters.categories is not None:
        selected = [r for r in selected if r['category'] in filters.categories]
    selected = [r for r in selected if r['category'] not in filters.exclude_categories]
    if filters.merchant:
        selected = [r for r in selected if filters.merchant in r['merchant'] or filters.merchant in r['description']]
    terms = [term.strip().casefold() for term in (filters.keywords or []) if term.strip()]
    if terms:
        selected = [r for r in selected if any(term in ' '.join((r['merchant'], r['description'],
                    r.get('platform_category', ''), r['category'], r.get('search_original', ''))).casefold() for term in terms)]
    if filters.amount_gt_minor is not None:
        selected = [r for r in selected if r['amount_minor'] > filters.amount_gt_minor]
    unknown_location = 0
    if filters.city:
        confirmed = []
        for row in selected:
            item = dict(row)
            if row['city'] and row['city'].removesuffix('市') == filters.city.removesuffix('市'):
                confirmed.append(item)
            elif not row['city'] and has_location_clue(row, filters.city):
                item.update(city=filters.city, location_basis='商户或商品说明明确包含：'+filters.city)
                confirmed.append(item)
            elif not row['city']:
                unknown_location += 1
        if not confirmed and unknown_location:
            return {'dataset_version': version, 'needs_clarification': True,
                    'question': f'账单缺少足够的{redact(filters.city)}地点依据。请提供行程起止日期；按日期查询只能说明该期间支出，不能证明都发生在该地。',
                    'unknown_location_count': unknown_location, 'filters': filters.model_dump(mode='json')}
        selected = confirmed
    selected.sort(key=lambda r: (r['occurred_at'], r['record_id']), reverse=True)
    inflow = sum(r['amount_minor'] for r in selected if r['direction'] == 'IN')
    outflow = sum(r['amount_minor'] for r in selected if r['direction'] == 'OUT')
    expense = sum(r['amount_minor'] for r in selected if is_expense(r))
    refund = sum(r['amount_minor'] for r in selected if r['kind'] == 'REFUND' and r.get('refund_of'))
    groups = defaultdict(int)
    for row in selected:
        if is_expense(row):
            groups[row['category']] += row['amount_minor']
        elif row['kind'] == 'REFUND' and row.get('refund_of'):
            groups[row['category']] -= row['amount_minor']
    details = [public_row(r) for r in selected[filters.offset:filters.offset+filters.limit]]
    categories = [{'category': c, 'amount_minor': n} for c,n in sorted(groups.items(), key=lambda pair:-pair[1])]
    return {'dataset_version': version, 'count': len(selected), 'start': str(start), 'end': str(end),
            'sources':sorted({r['source'] for r in selected}),
            'currency': 'CNY', 'filters': filters.model_dump(mode='json'), 'expense_minor': expense,
            'linked_refund_minor': refund, 'net_expense_minor': expense-refund,
            'inflow_minor': inflow, 'outflow_minor': outflow, 'cash_change_minor': inflow-outflow,
            'unlinked_refund_count': sum(r['record_id'] in unlinked for r in selected),
            'transfer_count': sum(r['kind'] == 'TRANSFER' and not is_expense(r) for r in selected),
            'unknown_location_count': unknown_location, 'by_category': categories, 'rows': details,
            'cash_trend': cash_trend(selected, start, end),
            'has_more': filters.offset+len(details) < len(selected),
            'scope_note': '日期含两端；未经用户确认为消费的转账按资金移动处理；只扣除可关联原消费的退款。净流入不等于可投资金额。'}


def summary(data):
    if 'message' in data:
        return data['message']
    if data.get('needs_clarification'):
        return data['question']
    if 'net_expense_minor' not in data:
        if 'rows' in data:
            return f"本次查看 {data['count']} 条明细，数据版本 {data['dataset_version']}。"
        return f"当前已导入 {data['count']} 条记录，数据版本 {data['dataset_version']}。"
    amount = data['net_expense_minor']
    filters = data.get('filters') or {}
    scope = []
    if filters.get('categories'):
        scope.append('类别：'+'、'.join(filters['categories']))
    if filters.get('exclude_categories'):
        scope.append('排除类别：'+'、'.join(filters['exclude_categories']))
    if filters.get('merchant'):
        scope.append('商户：'+filters['merchant'])
    if filters.get('keywords'):
        scope.append('相关词（任一匹配）：'+'、'.join(filters['keywords']))
    if filters.get('city'):
        scope.append('有地点依据的城市：'+filters['city'])
    if filters.get('amount_gt_minor') is not None:
        scope.append(f"单笔金额大于 {Decimal(filters['amount_gt_minor'])/100:,.2f} 元")
    scope_text = ('筛选范围：'+'；'.join(scope)+'。\n') if scope else ''
    categories = '；'.join(f"{r['category']} {Decimal(r['amount_minor'])/100:,.2f} 元" for r in data['by_category'])
    return (f"{data['start']} 至 {data['end']}，本次筛选 {data['count']} 条记录，"
            f"净消费 {Decimal(amount)/100:,.2f} 元。\n" + scope_text + (categories+'。\n' if categories else '') + data['scope_note'])

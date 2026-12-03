"""Shared statement wording and display hints; no model, API or GUI dependency."""
from decimal import Decimal
import re

METRIC_LABELS = {'net_expense_minor':'净消费', 'expense_minor':'消费支出',
                 'cash_change_minor':'净流入', 'inflow_minor':'总流入',
                 'outflow_minor':'总流出', 'linked_refund_minor':'关联退款'}
NUMBER = re.compile(r'\d+(?:,\d{3})*(?:\.\d+)?')


def narrowed_scope(data):
    filters = data.get('filters') or {}
    return (filters.get('period') not in (None,'全部') or any(filters.get(key)
        for key in ('start','end','categories','exclude_categories','merchant','keywords','city'))
        or filters.get('amount_gt_minor') is not None)


def normalized(text, *, full_statement=True):
    text = re.sub(r'(?m)^(?:#{1,3}\s+|[-*]\s+|\d+[.、]\s+)','',text)
    text = text.replace('**','').replace('`','')
    text = re.sub(r'[^\S\n]+', '', text)
    metrics = r'(?=净消费|消费支出|净流入|总流入|总流出|关联退款)'
    text = re.sub(r'本次'+metrics,'',text)
    if full_statement:
        text = re.sub(r'(?:这份账单|本次账单)(?:的)?'+metrics,'',text)
    text = re.sub(r'(?<=\D)(?:为|是|[:：])(?=[+-]?\d)','',text)
    return NUMBER.sub(lambda m: format(Decimal(m[0].replace(',', '')).normalize(), 'f'), text)


def metric_is_present(data, text):
    metric = data.get('metric','net_expense_minor')
    claim = f"{METRIC_LABELS[metric]}{Decimal(data[metric])/100:.2f}元"
    return normalized(claim) in normalized(text,full_statement=not narrowed_scope(data))

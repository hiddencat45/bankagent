"""Reconcile signed CNY cash flows and legacy refunds linked to a purchase."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Entry(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=80)
    date: date
    label: str = Field(min_length=1, max_length=100)
    kind: Literal['消费', '退款', '已收分摊'] | None = None
    amount_minor: int = Field(strict=True, ge=-10**10, le=10**10)
    original_id: str | None = Field(default=None, max_length=80)
    generated_id: bool = False

    @property
    def signed_amount(self):
        if self.kind and self.amount_minor <= 0:
            raise ValueError(f'{self.id} 带有收支标识时须按原格式填写正整数分。')
        if self.amount_minor == 0:
            raise ValueError(f'{self.id} 的金额为零，请核对已入账金额。')
        return -self.amount_minor if self.kind == '消费' else self.amount_minor


class Trip(BaseModel):
    model_config = ConfigDict(extra='forbid')
    currency: Literal['CNY']
    rows: list[Entry] = Field(min_length=1, max_length=1000)

    def reconcile(self):
        entries = {row.id: row for row in self.rows}
        if len(entries) != len(self.rows):
            raise ValueError('同一份账单中出现重复流水编号。')
        purchases = {row.id: {'id':row.id, 'label':row.label, 'date':row.date.isoformat(),
                               'paid':-row.signed_amount, 'refund':0, 'shared':0, 'linked':[]}
                     for row in self.rows if row.signed_amount < 0}
        for row in self.rows:
            if row.signed_amount < 0:
                if row.original_id is not None:
                    raise ValueError(f'支出 {row.id} 应独立列出。')
                continue
            if row.kind is None and row.original_id is None:
                continue
            target = purchases.get(row.original_id)
            if target is None or entries[row.original_id].date > row.date:
                raise ValueError(f'{row.id} 的原消费编号或入账日期需要核对。')
            if row.kind == '退款':
                target['refund'] += row.amount_minor
            elif row.kind == '已收分摊':
                target['shared'] += row.amount_minor
            target['linked'].append(row.model_dump(mode='json'))
        for item in purchases.values():
            item['net'] = item['paid'] - sum(link['amount_minor'] for link in item['linked'])
            if item['net'] < 0:
                raise ValueError(f'{item["id"]} 的关联入账合计超过原支出。')
        totals = {k:sum(item[k] for item in purchases.values()) for k in ('paid','refund','shared','net')}
        flows = [{'id':row.id, 'date':row.date.isoformat(), 'label':row.label,
                  'amount_minor':row.signed_amount, 'original_id':row.original_id} for row in self.rows]
        inflow = sum(max(flow['amount_minor'], 0) for flow in flows)
        return {**totals, 'currency':self.currency, 'rows':list(purchases.values()), 'entries':flows,
                'inflow_minor':inflow, 'outflow_minor':totals['paid'], 'change_minor':inflow-totals['paid']}


class SavedStatement(Trip):
    # The upload size limit applies to one file, not to accumulated history.
    rows: list[Entry] = Field(min_length=1)
    aliases: dict[str, str] = Field(default_factory=dict)

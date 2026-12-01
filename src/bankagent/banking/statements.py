"""Canonical personal statements: local records, classification and safe projections."""
from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


CATEGORIES = ('餐饮', '交通', '住宿', '购物', '生活缴费', '医疗', '教育', '娱乐', '收入', '转账', '待确认')
RULES = {
    '餐饮': ('餐饮', '餐厅', '食堂', '外卖', '咖啡', '奶茶', '早餐', '午餐', '晚餐'),
    '交通': ('交通', '地铁', '公交', '打车', '滴滴', '铁路', '高铁', '车票'),
    '住宿': ('酒店', '宾馆', '民宿', '住宿'),
    '医疗': ('医院', '药店', '医疗', '挂号'),
    '教育': ('学费', '书店', '教育', '培训'),
    '生活缴费': ('电费', '水费', '燃气', '话费', '缴费'),
    '娱乐': ('电影', '游戏', '娱乐'),
    '购物': ('超市', '商店', '购物', '服饰', '便利店'),
}


def redact(value):
    text = str(value or '')
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[邮箱]', text)
    text = re.sub(r'(?<!\d)(?:\d[ -]?){7,}\d[Xx]?(?!\d)', '[标识已隐藏]', text)
    return re.sub(r'(?:姓名|收款人|付款人|身份证|手机号|支付账号)[:：]\s*[^\s，,；;]+', '[个人标识已隐藏]', text)


class Transaction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: str = Field(min_length=1, max_length=100)
    source: Literal['wechat', 'alipay', 'standard']
    source_record_id: str = Field(default='', max_length=160)
    merchant_order_id: str = Field(default='', max_length=160)
    original_id: str = Field(default='', max_length=160)
    link_id: str = Field(default='', max_length=160)
    occurred_at: datetime
    amount_minor: int = Field(strict=True, gt=0, le=10**12)
    direction: Literal['IN', 'OUT', 'NEUTRAL']
    kind: Literal['EXPENSE', 'INCOME', 'TRANSFER', 'REFUND', 'NEUTRAL']
    currency: Literal['CNY'] = 'CNY'
    merchant: str = Field(default='', max_length=500)
    description: str = Field(default='', max_length=1000)
    platform_category: str = Field(default='', max_length=100)
    payment_channel: str = Field(default='', max_length=100)
    status: str = Field(default='', max_length=100)
    city: str = Field(default='', max_length=100)
    location_basis: str = Field(default='', max_length=500)
    category: str = '待确认'
    category_basis: str = '缺少可核实分类'
    category_confidence: Literal['high', 'medium', 'unknown'] = 'unknown'
    expense_confirmed: bool = False
    raw: dict[str, str] = Field(default_factory=dict)


def classify(row, merchant_rules=None):
    data = dict(row)
    if data.get('category_basis') == '单笔人工纠正':
        return data
    merchant = data['merchant'].strip()
    rule = (merchant_rules or {}).get(merchant)
    if rule and data['kind'] in ('EXPENSE', 'REFUND'):
        category, basis, confidence = rule, '用户确认的商户规则', 'high'
    elif data['kind'] == 'TRANSFER':
        category, basis, confidence = '转账', '平台交易类型；资金移动不直接算消费', 'high'
    elif data['kind'] == 'INCOME':
        category, basis, confidence = '收入', '平台收支方向', 'high'
    elif data.get('platform_category') in CATEGORIES:
        category, basis, confidence = data['platform_category'], '平台原始分类', 'high'
    else:
        text = ' '.join((data.get('platform_category', ''), merchant, data['description']))
        hit = next(((category, word) for category, words in RULES.items() for word in words if word in text), None)
        category, basis, confidence = ((hit[0], '通用规则：'+hit[1], 'medium') if hit else
                                       ('待确认', '缺少可核实分类', 'unknown'))
    data.update(category=category, category_basis=basis, category_confidence=confidence)
    return data


def public_row(row):
    """No platform identifiers or raw source fields leave the local store."""
    fields = ('record_id', 'source', 'occurred_at', 'amount_minor', 'direction', 'kind', 'currency',
              'merchant', 'description', 'category', 'category_basis', 'category_confidence',
              'city', 'location_basis', 'batch_id')
    sensitive_text = {'merchant', 'description', 'category_basis', 'location_basis', 'city'}
    result = {key: redact(row[key]) if key in sensitive_text else row.get(key) for key in fields}
    # Local opaque row/batch handles are needed for evidence/correction; never platform IDs.
    result['record_id'] = row['record_id']
    result['batch_id'] = row.get('batch_id')
    if row.get('refund_note'):
        result['refund_note'] = row['refund_note']
    if row['kind'] == 'TRANSFER':
        result['merchant'] = '个人转账对方'
        result['expense_confirmed'] = row.get('expense_confirmed',False)
        result['description'] = ('转账（用户确认用于'+row['category']+'）' if result['expense_confirmed']
                                 else '转账（用途尚未确认为消费）')
    return result

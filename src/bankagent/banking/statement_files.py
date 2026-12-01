"""Source-field adapters for WeChat/Alipay CSV/XLSX and standard JSON."""
import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import PurePath
import re
from uuid import uuid4
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError

from bankagent.banking.statements import Transaction, classify


MAX_FILE_BYTES = 8_000_000
MAX_ROWS = 20000
ALIASES = {
    'time': ('交易时间', '交易日期', '付款时间', '交易创建时间', '时间', '日期'),
    'merchant': ('交易对方', '交易对方类别', '商户名称', '商户', '摘要'),
    'description': ('商品', '商品名称', '商品说明', '备注'),
    'direction': ('收/支', '收支', '收支方向'),
    'amount': ('金额(元)', '金额', '交易金额(元)'),
    'type': ('交易类型', '类型'), 'category': ('交易分类', '分类'),
    'channel': ('支付方式', '支付渠道', '收/付款方式'),
    'status': ('当前状态', '交易状态', '状态'),
    'id': ('交易单号', '交易订单号', '交易号', '流水号'),
    'merchant_id': ('商户单号', '商家订单号'),
    'original_id': ('原交易单号', '原交易订单号', '关联流水号'),
    'city': ('城市', '交易城市'), 'address': ('地址', '门店地址'),
}


def clean(value):
    return str(value if value is not None else '').strip().replace('\u3000', ' ')


def header(value):
    return re.sub(r'\s+', '', clean(value)).replace('（', '(').replace('）', ')')


def _amount(value):
    text = re.sub(r'[¥￥,，\s]', '', clean(value))
    if not re.fullmatch(r'[+-]?\d+(?:\.\d{1,2})?', text):
        raise ValueError('金额须为精确到分的数字')
    amount = Decimal(text) * 100
    if not 0 < abs(amount) <= 10**12:
        raise ValueError('金额超出范围或为零')
    return int(amount)


def _time(value):
    if isinstance(value, datetime):
        return value
    text = clean(value).replace('/', '-').replace('年', '-').replace('月', '-').replace('日', '')
    for pattern in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            pass
    raise ValueError('交易时间无法识别')


def _table(filename, content):
    suffix = PurePath(filename).suffix.lower()
    if suffix == '.csv':
        for encoding in ('utf-8-sig', 'gb18030'):
            try:
                text = content.decode(encoding)
                return list(csv.reader(StringIO(text), strict=True))
            except UnicodeDecodeError:
                pass
            except csv.Error:
                raise ValueError('CSV 列或引号损坏，请使用原始导出文件') from None
        raise ValueError('CSV 编码无法识别，请使用原始导出文件')
    if suffix == '.xlsx':
        from openpyxl import load_workbook
        try:
            with ZipFile(BytesIO(content)) as archive:
                if sum(entry.file_size for entry in archive.infolist()) > 100_000_000:
                    raise ValueError('Excel 解压后过大')
            workbook = load_workbook(BytesIO(content), read_only=True, data_only=True, keep_links=False)
            try:
                sheet = workbook.active
                rows = []
                for row in sheet.iter_rows(values_only=True):
                    rows.append(list(row))
                    if len(rows) > MAX_ROWS + 100:
                        raise ValueError('每次最多导入 20000 条记录')
                return rows
            finally:
                workbook.close()
        except (BadZipFile, KeyError, OSError, ParseError):
            raise ValueError('Excel 文件损坏或格式不受支持') from None
    raise ValueError('请选择微信或支付宝 CSV/XLSX，或标准 JSON 账单')


def parse_file(filename, content):
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError('账单文件须为 1 字节至 8 MB')
    digest = hashlib.sha256(content).hexdigest()
    if PurePath(filename).suffix.lower() == '.json':
        from bankagent.banking.travel import Trip
        trip = Trip.model_validate(json.loads(content.decode('utf-8-sig')))
        trip.reconcile()
        rows = []
        for item in trip.rows:
            rows.append(classify(Transaction(record_id='s-'+uuid4().hex, source='standard',
                source_record_id='' if item.generated_id else item.id, original_id=item.original_id or '',
                occurred_at=datetime.combine(item.date, datetime.min.time()), amount_minor=abs(item.signed_amount),
                direction='OUT' if item.signed_amount < 0 else 'IN',
                kind='REFUND' if item.kind == '退款' else 'EXPENSE' if item.signed_amount < 0 else 'INCOME',
                merchant=item.label).model_dump(mode='json')))
        return {'digest': digest, 'source': 'standard', 'rows': rows, 'ignored': 0, 'warnings': []}
    table = _table(filename, content)
    index = next((i for i, row in enumerate(table[:80])
                  if set(map(header, row)) & set(ALIASES['time']) and
                  set(map(header, row)) & set(ALIASES['amount']) and
                  set(map(header, row)) & set(ALIASES['merchant'])), None)
    if index is None:
        raise ValueError('未识别到交易时间、金额和交易对方表头')
    columns = [header(c) for c in table[index]]
    if len([c for c in columns if c]) != len(set(c for c in columns if c)):
        raise ValueError('账单表头重复，请核对原始文件')
    metadata = ' '.join(clean(v) for row in table[:index+1] for v in row)
    source = ('alipay' if '支付宝' in metadata or '交易订单号' in columns or '交易分类' in columns
              else 'wechat' if '微信' in metadata or '交易类型' in columns else 'standard')
    rows, ignored = [], 0
    for offset, cells in enumerate(table[index+1:], index+2):
        if not any(clean(c) for c in cells):
            continue
        raw = {key: clean(value) for key, value in zip(columns, cells) if key}
        def get(field):
            return next((raw[k] for k in ALIASES[field] if raw.get(k)), '')
        if not get('time') or not get('amount'):
            if any(word in ' '.join(raw.values()) for word in ('共计', '统计', '导出', '温馨提示', '收支合计', '-----')):
                continue
            raise ValueError(f'第 {offset} 行缺少交易时间或金额，尚未导入')
        status = get('status')
        if any(word in status for word in ('失败', '关闭', '待支付', '等待付款', '已取消', '退款中', '处理中')):
            ignored += 1
            continue
        try:
            amount = _amount(get('amount'))
            direction = get('direction')
            if source == 'standard' and not direction:
                direction = '支出' if amount < 0 else '收入'
            normalized = {'支出':'OUT', '收入':'IN', '不计收支':'NEUTRAL', '/':'NEUTRAL', '不计入收支':'NEUTRAL', '其他':'NEUTRAL'}.get(direction)
            if normalized is None:
                raise ValueError('收支方向无法识别')
            description = get('description')
            type_text = get('type')
            refund = '退款' in type_text or (normalized == 'IN' and ('退款' in status or '退款' in description))
            transfer = any(w in type_text + get('category') for w in ('转账', '红包', '充值', '提现', '理财'))
            kind = ('REFUND' if refund else 'TRANSFER' if transfer else
                    {'OUT':'EXPENSE', 'IN':'INCOME', 'NEUTRAL':'NEUTRAL'}[normalized])
            city, basis = get('city'), ''
            if city:
                basis = '平台城市字段'
            elif get('address'):
                match = re.search(r'([\u4e00-\u9fff]{2,6}市)', get('address'))
                if match:
                    city, basis = match[1].removesuffix('市'), '平台地址：'+get('address')
            item = Transaction(record_id='s-'+uuid4().hex, source=source, source_record_id=get('id'),
                merchant_order_id=get('merchant_id'), original_id=get('original_id'), occurred_at=_time(get('time')),
                amount_minor=abs(amount), direction=normalized, kind=kind, merchant=get('merchant'),
                description=description, platform_category=get('category'), payment_channel=get('channel'),
                status=status, city=city, location_basis=basis, raw=raw)
            rows.append(classify(item.model_dump(mode='json')))
        except (ValueError, InvalidOperation):
            raise ValueError(f'第 {offset} 行的日期、金额或字段需要核对，尚未导入') from None
        if len(rows) > MAX_ROWS:
            raise ValueError('每次最多导入 20000 条记录')
    if not rows:
        raise ValueError('文件中没有可导入的已发生交易')
    return {'digest': digest, 'source': source, 'rows': rows, 'ignored': ignored, 'warnings': []}

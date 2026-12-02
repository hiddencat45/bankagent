"""Grounded statement prose; calculations remain in the statement tools."""
from decimal import Decimal
import re

from bankagent.banking.statement_analysis import summary


NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')


def numbers(text):
    return {Decimal(value.replace(',', '')) for value in NUMBER.findall(text)}


def observation(result):
    data = result.get('data') or {}
    return {**result, 'display_summary': summary(data),
            'display_amounts': {key: str(Decimal(value) / 100) for key, value in data.items()
                                if key.endswith('_minor') and type(value) is int}}


def grounded_reply(text, results):
    text = text.replace('**', '').replace('`', '')
    last = results[-1]
    data = last.get('data') or {}
    if last['status'] != 'COMPLETED' or data.get('needs_clarification') or data.get('category_proposal'):
        return summary(data)
    allowed, amounts = set(), set()

    def collect(value, key=''):
        if key in {'record_id', 'batch_id', 'source_record_id', 'merchant_order_id'}:
            return
        if isinstance(value, dict):
            for name, item in value.items():
                collect(item, name)
        elif isinstance(value, list):
            for item in value:
                collect(item, key)
        elif type(value) is int:
            allowed.add(abs(Decimal(value) / 100 if key.endswith('_minor') else Decimal(value)))
            if key.endswith('_minor'):
                amounts.add(Decimal(value) / 100)
        elif isinstance(value, str):
            allowed.update(numbers(value))

    for result in results:
        if result['operation'].startswith('STATEMENT_') and result['status'] == 'COMPLETED':
            collect(result['data'])
    # This is a numeric grounding check, not a proof of every semantic assertion.
    money_literals = re.findall(r'([-+]?\d[\d,]*(?:\.\d+)?)\s*(?:元|块)', text)
    money_literals += re.findall(r'[¥￥]\s*([-+]?\d[\d,]*(?:\.\d+)?)', text)
    metrics = {'净消费':'net_expense_minor', '净流入':'cash_change_minor',
               '总流入':'inflow_minor', '总流出':'outflow_minor', '关联退款':'linked_refund_minor'}
    metric_mismatch = False
    for label, field in metrics.items():
        for literal in re.findall(label+r'[^\d。！？\n]{0,10}?([-+]?\d[\d,]*(?:\.\d+)?)\s*元', text):
            if field in data and Decimal(literal.replace(',', '')) != Decimal(data[field])/100:
                metric_mismatch = True
    if (metric_mismatch or not text.strip() or not numbers(text) <= allowed
            or any(Decimal(value.replace(',', '')) not in amounts for value in money_literals)):
        sentences = [part.strip() for part in re.split(r'(?<=[。！？])|\n', text) if part.strip()]
        if len(sentences) > 1:
            supported = [part for part in sentences if grounded_reply(part, results) == part]
            if supported:
                return '\n'.join(supported)
        return summary(data)
    return text.strip()


class StatementStream:
    """Forward completed, numerically grounded sentences as the provider produces them."""
    def __init__(self, results):
        self.results, self.buffer = results, ''

    def feed(self, delta, stream):
        if stream.calls:
            return
        self.buffer += delta.get('content') or ''
        while match := re.search(r'[。！？\n]', self.buffer):
            sentence, self.buffer = self.buffer[:match.end()], self.buffer[match.end():]
            if sentence.strip() and grounded_reply(sentence, self.results) == sentence.strip():
                from bankagent.agent.progress import validated_segment
                validated_segment(sentence)

"""Grounded statement prose; calculations remain in the statement tools."""
from decimal import Decimal
import re

from bankagent.banking.statement_analysis import summary
from bankagent.banking.statement_presentation import METRIC_LABELS, NUMBER, normalized, narrowed_scope, metric_is_present


def fact_clauses(data):
    """Complete numeric clauses, bound to the latest query's fields and categories."""
    facts = []
    for field, label in METRIC_LABELS.items():
        if field in data:
            facts.append(f'{label}{Decimal(data[field])/100:.2f}元')
    for row in data.get('by_category', []):
        for suffix in ('', '消费', '净消费'):
            facts.append(f"{row['category']}{suffix}{Decimal(row['amount_minor'])/100:.2f}元")
    leading = next((r['category'] for r in data.get('by_category', []) if r['amount_minor'] > 0), None)
    if leading:
        facts.append('主要是'+leading)
    if data.get('start') and data.get('end'):
        facts.append(f"{data['start']}至{data['end']}")
        facts.append(f"统计范围{data['start']}至{data['end']}")
        facts.append(f"日期范围{data['start']}至{data['end']}")
        if data['start'][:4] == data['end'][:4]:
            facts.append(f"{data['start'][5:]}至{data['end'][5:]}")
    if 'count' in data:
        if 'net_expense_minor' in data:
            facts.append(f"本次筛选{data['count']}条记录")
            facts.append(f"共{data['count']}条记录")
        elif 'rows' in data:
            facts.append(f"本次查看{data['count']}条明细")
        else:
            facts.append(f"当前已导入{data['count']}条记录")
    if 'dataset_version' in data:
        facts.append(f"数据版本{data['dataset_version']}")
    return facts


def reply_summary(data):
    """A small factual fallback; full scope notes remain in expandable evidence."""
    if 'net_expense_minor' not in data or data.get('needs_clarification'):
        return summary(data)
    if not data['count']:
        return '当前范围没有匹配的记录，可以调整时间或筛选条件。'
    view = data.get('view','auto')
    if view == 'details':
        return f"本次展示{len(data['rows'])}条明细。" + ('还有更多匹配记录，可以继续看下一页。' if data.get('has_more') else '')
    if view == 'trend':
        return '已按日期整理收支变化。图中分别显示流入和流出，包含资金转移。'
    metric = data.get('metric','net_expense_minor') if view == 'summary' else 'net_expense_minor'
    text = f"{METRIC_LABELS[metric]}**{Decimal(data[metric])/100:,.2f}元**。"
    if view != 'summary' and len(data.get('by_category',[])) > 1:
        leading = next((r for r in data['by_category'] if r['amount_minor'] > 0),None)
        if leading:
            text += f"{leading['category']} {Decimal(leading['amount_minor'])/100:,.2f} 元。"
    return text


def observation(result):
    data = result.get('data') or {}
    return {**result, 'display_summary': reply_summary(data), 'display_facts': fact_clauses(data),
            'display_amounts': {key: str(Decimal(value) / 100) for key, value in data.items()
                                if key.endswith('_minor') and type(value) is int}}


def grounded_reply(text, results):
    last = results[-1]
    data = last.get('data') or {}
    if last['status'] != 'COMPLETED' or data.get('needs_clarification') or data.get('category_proposal'):
        return reply_summary(data)
    if data.get('view') == 'summary' and not metric_is_present(data,text):
        return reply_summary(data)
    facts = {normalized(fact) for fact in fact_clauses(data)}
    # Validate complete clauses, not membership in a bag of numbers. Unknown
    # numeric wording falls back to the tool summary instead of guessing its meaning.
    sentences = re.split(r'[。！？\n]', normalized(text,full_statement=not narrowed_scope(data)))
    unsupported = any(any(part and part not in facts for part in re.split(r'[，,；;]', sentence))
                      for sentence in sentences if NUMBER.search(sentence) or
                      re.search(r'元|块|[¥￥%％]|百分之', sentence))
    if unsupported or not text.strip():
        sentences = [part.strip() for part in re.split(r'(?<=[。！？])|\n', text) if part.strip()]
        if len(sentences) > 1:
            supported = [part for part in sentences if grounded_reply(part, results) == part]
            if supported:
                return '\n'.join(supported)
        return reply_summary(data)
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

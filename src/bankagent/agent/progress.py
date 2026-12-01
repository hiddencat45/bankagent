"""Request-scoped lifecycle events; no prompts, identities or raw reasoning."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import threading
import time


class QueryCancelled(Exception):
    pass


_current = ContextVar('agent_progress', default=None)
LABELS = {
    'model': '理解问题与整理工具结果',
    'statement_overview': '核对账单数据范围',
    'statement_query': '筛选账单并计算汇总',
    'statement_details': '核对账单明细依据',
    'statement_category_proposal': '准备待确认的分类建议',
    'wealth_product_terms': '检索产品份额条款',
    'wealth_plan': '按资金计划筛选比较',
    'wealth_screening': '核对产品条件与到账安排',
    'wealth_rag': '检索并核对条款依据',
    'get_balance': '查询账户余额',
    'query_expenses': '计算模拟账户消费',
    'query_transactions': '查询模拟账户流水',
    'update_wealth_needs': '核对待保存的账户需求',
}


class RunProgress:
    def __init__(self, emit, *, cancellable=True):
        self.emit = emit
        self.cancellable = cancellable
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.close_response = None
        self.sequence = 0
        self.depth = 0

    def cancel(self):
        if not self.cancellable:
            return False
        self.cancelled.set()
        close = self.close_response
        if close:
            def disconnect():
                try:
                    close()
                except Exception:
                    pass  # The worker reports the final result; never log response details.
            threading.Thread(target=disconnect, daemon=True).start()
        return True

    def check(self):
        if self.cancellable and self.cancelled.is_set():
            raise QueryCancelled()

    @contextmanager
    def bind(self):
        token = _current.set(self)
        try:
            yield self
        finally:
            _current.reset(token)


def current():
    return _current.get()


def checkpoint():
    if value := current():
        value.check()


@contextmanager
def activity(name):
    value = current()
    if value is None:
        yield
        return
    value.check()
    if value.depth:
        yield
        return
    value.sequence += 1
    ident = f'tool-{value.sequence}'
    label = LABELS.get(name, '核对待确认操作' if name.startswith('prepare_') else '读取业务结果')
    started = time.monotonic()
    value.emit('status', {'step': 'executing', 'status_value': 'PROCESSING',
                         'activity': {'id': ident, 'label': label, 'phase': 'started'}})
    value.depth += 1
    try:
        yield
        value.check()
    except Exception:
        value.emit('status', {'step': 'executing', 'status_value': 'PROCESSING',
                             'activity': {'id': ident, 'label': label, 'phase': 'stopped' if value.cancelled.is_set() else 'failed'}})
        raise
    else:
        value.emit('status', {'step': 'executing', 'status_value': 'PROCESSING',
                             'activity': {'id': ident, 'label': label, 'phase': 'completed',
                                          'elapsed_ms': round((time.monotonic()-started)*1000)}})
    finally:
        value.depth -= 1


def call(name, function):
    with activity(name):
        return function()


def tracked(name):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            return call(name, lambda: function(*args, **kwargs))
        return wrapped
    return decorate


def validated_segment(text):
    value = current()
    if value is not None and text.strip():
        value.check()
        value.emit('message', {'text': text, 'stream_phase': 'preview', 'source': 'validated_model'})

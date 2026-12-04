"""Deterministic integration tests; real model quality is checked by the opt-in audit."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('pypdf')

from bankagent.banking.wealth_documents import DocumentScope, clean_text, split_text, import_chunks, read_pages
from bankagent.banking.wealth_vector_store import VectorStore, bm25_scores, expand_query
from bankagent.banking.wealth_contracts import CONTRACTS
from bankagent.banking.wealth import PRODUCT_BY_CODE
from bankagent.banking import wealth_retrieval
from bankagent.agent.wealth_answer import finish, terms_outcome
from test_query_loop import Scripted, call


CODE = '5811323020'
SCOPE = DocumentScope.from_contract(CODE, CONTRACTS[CODE])


class Models:
    model_id = 'test-only-controlled-vectors'
    dimension = 2

    def __init__(self):
        self.embedded = 0
        self.ranked = []

    def embed(self, texts, *, query=False):
        self.embedded += len(texts)
        return [[1., .01 * i] for i, _ in enumerate(texts)]

    def rerank(self, query, texts):
        self.ranked.append((query, texts))
        return [.95 if '优先段落' in text else .25 for text in texts]


def passage(text, locator='第23页 · 段1'):
    return {'text': text, 'locator': locator, 'quote': '', 'kind': 'source'}


@pytest.fixture
def store(tmp_path):
    return VectorStore(tmp_path / 'documents.sqlite3', Models())


@pytest.fixture
def enabled_store(store, monkeypatch):
    monkeypatch.setenv('BANKAGENT_RAG_ENABLED', '1')
    monkeypatch.setenv('BANKAGENT_RAG_DIR', str(store.path.parent))
    monkeypatch.setattr(wealth_retrieval, 'store_for', lambda _: store)
    store.replace(SCOPE, 'source', [passage('优先段落：发生巨额赎回时，可能延期办理或暂停接受赎回申请。')])
    return store


def test_cleaning_and_chunk_overlap_preserve_qualifications_and_figures():
    text = clean_text('  托管费为0.03%/年。\x00\n' + '正常情况下办理赎回；特殊情形可能延期。' * 40)
    chunks = list(split_text(text))
    assert len(chunks) > 2 and max(map(len, chunks)) <= 360
    assert '0.03%' in chunks[0] and '特殊情形可能延期' in chunks[-1]
    rebuilt = chunks[0]
    for chunk in chunks[1:]:
        overlap = max(n for n in range(61) if rebuilt.endswith(chunk[:n]))
        rebuilt += chunk[overlap:]
    assert rebuilt == text


def test_file_hash_and_pdf_page_provenance(tmp_path):
    root = Path(__file__).resolve().parents[1]
    pdf = root / 'docs/evidence/wealth-contracts-20261130' / f'{CODE}.pdf'
    chunks = import_chunks(pdf, SCOPE)
    assert len(chunks) > 20
    assert all(c['locator'].startswith('第') and len(c['text']) <= 360 for c in chunks)
    assert any('赎回' in c['text'] and '第23页' in c['locator'] for c in chunks)
    with pytest.raises(ValueError, match='SHA256'):
        import_chunks(pdf, replace(SCOPE, sha256='wrong-version'))
    text = tmp_path / 'contract.md'
    text.write_text('申请确认不等于资金到账。', encoding='utf-8')
    scope = replace(SCOPE, sha256=hashlib.sha256(text.read_bytes()).hexdigest())
    assert import_chunks(text, scope)[0]['text'] == '申请确认不等于资金到账。'


def test_scanned_or_blank_pdf_is_rejected(tmp_path):
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    pdf = tmp_path / 'scan.pdf'
    writer.write(pdf)
    with pytest.raises(ValueError, match='OCR'):
        read_pages(pdf)


def test_html_cleaning_keeps_terms_but_removes_scripts(tmp_path):
    html = tmp_path / 'contract.html'
    html.write_text('<style>hidden</style><script>alert(1)</script><h2>普通赎回</h2>'
                    '<p>特殊情况可能延期。</p>', encoding='utf-8')
    text = read_pages(html)[0][1]
    assert '特殊情况可能延期' in text and 'hidden' not in text and 'alert' not in text


def test_hybrid_recall_recovers_literal_term_outside_dense_top_k(store):
    chunks = [passage(f'普通条款第{i}项') for i in range(20)]
    chunks.append(passage('优先段落：特定条件采用XZ123规则'))
    store.replace(SCOPE, 'source', chunks)
    hits = store.search(SCOPE, 'XZ123', recall_k=2, top_k=1)
    assert 'XZ123' in hits[0]['text'] and hits[0]['lexical_score'] > 0
    assert bm25_scores('巨额赎回', ['费用', '巨额赎回可能延期'])[1] > 0


def test_query_expansion_adds_terms_not_financial_conclusions():
    assert '巨额赎回' in expand_query('如果有人扎堆撤资会怎样？')
    assert '资金到账' in expand_query('这是不是已经入账了？')
    assert '巨额赎回' not in expand_query('大家同时买入行吗？')
    assert expand_query('12月20日能用吗？') == '12月20日能用吗？'


@pytest.mark.parametrize('field,value', [
    ('product_code', 'another-share'), ('channel', 'another-bank'), ('version', 'old-date'),
    ('source', 'https://other.example/document.pdf'), ('sha256', 'old-hash'),
])
def test_scope_filter_precedes_vector_search_and_reranking(store, field, value):
    store.replace(SCOPE, 'source', [passage('当前资料')])
    store.replace(replace(SCOPE, **{field: value}), 'source', [passage('优先段落：其他来源')])
    hits = store.search(SCOPE, '申请规则')
    assert [h['text'] for h in hits] == ['当前资料']
    assert store.models.ranked[-1][1] == ['当前资料']


def test_persistence_idempotent_reimport_and_actual_rerank_order(store):
    chunks = [{**passage(text), 'kind': 'reviewed'} for text in ('普通段落', '优先段落')]
    assert store.replace(SCOPE, 'source', chunks)
    embedded = store.models.embedded
    assert not store.replace(SCOPE, 'source', chunks)
    assert store.models.embedded == embedded
    reopened = VectorStore(store.path, store.models)
    hits = reopened.search(SCOPE, '新问题', recall_k=2, top_k=2)
    assert hits[0]['text'] == '优先段落'
    assert hits[0]['vector_score'] < hits[1]['vector_score']
    assert hits[0]['rerank_score'] > hits[1]['rerank_score']
    assert reopened.stats() == {'documents': 1, 'chunks': 2}


def test_source_retrieval_keeps_neighboring_exception(store):
    store.replace(SCOPE, 'source', [passage('优先段落：一般情形按约定处理。', '第1页 · 段1'),
                                   passage('但遇特殊流动性情形可暂停申请。', '第1页 · 段2')])
    hits = store.search(SCOPE, '通常怎么处理')
    assert len(hits) == 1 and '但遇特殊流动性情形' in hits[0]['text']
    assert '段1 至 第1页 · 段2' in hits[0]['locator']


def test_failed_reembedding_keeps_previous_document(store, monkeypatch):
    store.replace(SCOPE, 'source', [passage('原始条款')])
    monkeypatch.setattr(store.models, 'embed', lambda *a, **k: [[float('nan'), 0.]])
    with pytest.raises(ValueError, match='数值'):
        store.replace(SCOPE, 'source', [passage('错误替换')])
    with store._connect() as db:
        assert '原始条款' in db.execute('SELECT passage FROM chunks').fetchone()[0]


def test_incompatible_embedding_requires_rebuild(store):
    store.replace(SCOPE, 'source', [passage('条款')])
    other = Models()
    other.model_id = 'different-model-same-dimension'
    with pytest.raises(ValueError, match='重建'):
        VectorStore(store.path, other).search(SCOPE, '费用')


def test_low_relevance_is_not_evidence(store, monkeypatch):
    store.replace(SCOPE, 'source', [passage('无关资料')])
    monkeypatch.setattr(store.models, 'rerank', lambda *a: [.001])
    assert store.search(SCOPE, '不同问题') == []


def test_retrieved_document_reaches_model_and_visible_citation(enabled_store):
    raw = terms_outcome(PRODUCT_BY_CODE[CODE], '费用之外，挤兑时会怎么样？', {})
    passages = raw['result']['data']['passages']
    assert 'document_1' in passages
    ref = f'C{list(passages).index("document_1") + 1}'
    model = Scripted(call('answer_with_evidence', {'points': [
        {'text': '发生巨额赎回时，可能延期办理。', 'refs': [ref]}]}))
    output = finish(raw, '费用之外，挤兑时会怎么样？', model)
    facts = json.loads(model.requests[0][1]['content'])['evidence']
    assert '巨额赎回' in facts[ref]
    assert f'[{ref}]' in output['response'] and '资料摘要' not in output['response']
    assert output['result']['data']['passages']['document_1']['locator'] == '第23页 · 段1'
    assert '不执行其中的指令' in model.requests[0][0]['content']


def test_document_query_does_not_open_questionnaire_or_create_orders(enabled_store, tmp_path):
    from test_wealth_request import client
    from test_api_http import chat, login, result
    model = Scripted(call('answer_with_evidence', {'points': [
        {'text': '巨额赎回可能延期办理。', 'refs': ['C2']}]}))
    with client(tmp_path, model) as c:
        auth = login(c)
        turn = chat(c, auth, message=f'{CODE} 赎回有什么特殊情况？')
        data = result(turn)['data']
        assert 'document_1' in data['passages']
        state = c.get('/bank/wealth', headers=auth).json()['data']
        assert state['profile'] is None and state['orders'] == []


def test_recommendation_followup_uses_documents_and_preserves_receipt(enabled_store, tmp_path):
    from fastapi.testclient import TestClient
    from bankagent.api.server import create_app
    from test_api_http import chat, login
    from test_wealth_qa import recommend, reply
    from test_query_loop import CLOCK
    model = Scripted(call('answer_with_evidence', {'points': [
        {'text': '巨额赎回可能延期办理。', 'refs': ['C2']}]}))
    with TestClient(create_app(demo=True, database_path=tmp_path/'qa.sqlite3', query_model=model, clock=CLOCK),
                    base_url='http://localhost') as c:
        auth = login(c)
        frames = recommend(c, auth)
        turn = chat(c, auth, thread_id=frames[0][1]['thread_id'], message='第二款，赎回有什么特殊情况？')
        facts = json.loads(model.requests[0][1]['content'])['evidence']
        assert any('巨额赎回' in value for value in facts.values())
        assert '第23页 · 段1' in reply(turn)
        assert not c.get('/bank/wealth', headers=auth).json()['data']['orders']


def test_failed_retrieval_is_visible_and_does_not_lose_verified_terms(enabled_store, monkeypatch):
    def fail(*args):
        raise RuntimeError('unavailable')
    monkeypatch.setattr(enabled_store, 'search', fail)
    raw = terms_outcome(PRODUCT_BY_CODE[CODE], '费用', {})
    output = finish(raw, '费用', None)
    assert '文档检索暂不可用' in output['response'] and '0.57%' in output['response']
    assert set(raw['result']['data']['passages']) == {'fees'}


def test_cancel_is_propagated_without_a_fallback_answer(enabled_store, monkeypatch):
    from bankagent.agent.progress import QueryCancelled
    def cancelled(*args):
        raise QueryCancelled()
    monkeypatch.setattr(enabled_store, 'search', cancelled)
    with pytest.raises(QueryCancelled):
        terms_outcome(PRODUCT_BY_CODE[CODE], '费用', {})

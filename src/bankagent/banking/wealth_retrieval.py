"""Augment reviewed clauses with scoped document retrieval, preserving receipt shape."""
from functools import lru_cache
import logging
import os
from pathlib import Path

from bankagent.banking.wealth_contracts import contract_for, retrieve_passages
from bankagent.banking.wealth_documents import DocumentScope


def rag_directory():
    root = Path(__file__).resolve().parents[3]
    return Path(os.environ.get('BANKAGENT_RAG_DIR', str(root / '.wealth-rag')))


@lru_cache(maxsize=2)
def store_for(directory):
    from bankagent.banking.wealth_embeddings import LocalModels
    from bankagent.banking.wealth_vector_store import VectorStore
    root = Path(directory)
    return VectorStore(root / 'documents.sqlite3', LocalModels(root / 'models'))


def retrieve_for_question(product, question, defaults=()):
    passages = retrieve_passages(product, question, defaults)
    contract = contract_for(product)
    if not contract or os.environ.get('BANKAGENT_RAG_ENABLED', '1') == '0':
        return passages, ''
    directory = rag_directory()
    if not (directory / 'documents.sqlite3').exists():
        return passages, ('文档索引尚未建立，本次使用已核验条款。' if os.environ.get('BANKAGENT_RAG_DIR') else '')
    from bankagent.agent.progress import checkpoint, QueryCancelled
    checkpoint()
    try:
        hits = store_for(str(directory)).search(DocumentScope.from_contract(product['code'], contract), question)
    except QueryCancelled:
        raise
    except Exception:
        logging.getLogger(__name__).warning('Document retrieval unavailable; retaining reviewed clauses.')
        return passages, '文档检索暂不可用，本次仅依据已核验条款。'
    checkpoint()
    seen = {p['text'] for p in passages.values()}
    for i, hit in enumerate(hits, 1):
        if hit['text'] in seen:
            continue
        key = hit.get('topic') or f'document_{i}'
        if key in passages:
            continue
        # Retain exactly the existing passage fields consumed by citations and the desktop.
        passages[key] = {k: hit[k] for k in ('locator', 'text', 'quote')}
        seen.add(hit['text'])
    note = '' if hits else '文档库未找到足够相关的同版本资料，本次仅依据已核验条款。'
    return passages, note

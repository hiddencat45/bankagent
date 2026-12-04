"""SQLite-backed scoped vectors, exact cosine recall followed by a cross-encoder."""
from contextlib import closing
from collections import Counter
import json
import math
from pathlib import Path
import re
import sqlite3


def expand_query(query):
    """Expand domain vocabulary only; never infer a product fact or user condition."""
    query = query[:300]
    terms = []
    for pattern, term in (
        (r'取钱|拿回|取回|取出来|拿出来|撤资|提现', '赎回'),
        (r'到卡|入账|到银行卡|收到钱', '资金到账'),
        (r'不亏|亏钱|赔钱', '非保本 本金损失 风险'),
        (r'管理.*(?:报酬|收费)', '固定管理费'),
        (r'投到|投向|用来投资', '投资范围'),
    ):
        if re.search(pattern, query):
            terms.append(term)
    if re.search(r'同时|集中|挤兑|扎堆', query) and ('赎回' in terms or '赎回' in query):
        terms.append('巨额赎回 大额赎回')
    return query + ('\n检索术语：' + ' '.join(terms) if terms else '')


def bm25_scores(query, texts):
    """Chinese character bigrams plus literal alphanumerics; no external tokenizer."""
    def tokens(text):
        result = []
        for token in re.findall(r'[\u4e00-\u9fff]+|[a-z0-9]+(?:[.%-][a-z0-9]+)*', text.lower()):
            if re.fullmatch(r'[\u4e00-\u9fff]{2,}', token):
                result.extend(token[i:i+2] for i in range(len(token)-1))
            else:
                result.append(token)
        return Counter(result)
    documents = [tokens(text) for text in texts]
    average = sum(sum(d.values()) for d in documents) / max(1, len(documents)) or 1
    scores = [0.] * len(documents)
    for term in tokens(query):
        frequency = sum(term in doc for doc in documents)
        idf = math.log(1 + (len(documents) - frequency + .5) / (frequency + .5))
        for i, doc in enumerate(documents):
            count = doc[term]
            scores[i] += idf * count * 2.2 / (count + 1.2 * (.25 + .75 * sum(doc.values()) / average))
    return scores


def source_context(passages, index):
    """Include neighboring windows so a sentence's qualifications survive retrieval."""
    if passages[index].get('kind') != 'source':
        return passages[index], {index}
    indices = [i for i in range(max(0, index - 1), min(len(passages), index + 2))
               if passages[i].get('kind') == 'source']
    text = ''
    for i in indices:
        part = passages[i]['text']
        overlap = max((n for n in range(1, min(60, len(text), len(part)) + 1)
                       if text.endswith(part[:n])), default=0)
        text += ('\n' if text and not overlap else '') + part[overlap:]
    locators = list(dict.fromkeys(passages[i]['locator'] for i in indices))
    return {**passages[index], 'text': text, 'locator': ' 至 '.join((locators[0], locators[-1]))
            if len(locators) > 1 else locators[0]}, set(indices)


class VectorStore:
    def __init__(self, path, models):
        self.path, self.models = Path(path), models

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15)
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript('''
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS documents (
                scope TEXT NOT NULL, kind TEXT NOT NULL, fingerprint TEXT NOT NULL,
                PRIMARY KEY (scope, kind));
            CREATE TABLE IF NOT EXISTS chunks (
                scope TEXT NOT NULL, kind TEXT NOT NULL, ordinal INTEGER NOT NULL,
                passage TEXT NOT NULL, vector BLOB NOT NULL,
                PRIMARY KEY (scope, kind, ordinal),
                FOREIGN KEY (scope, kind) REFERENCES documents(scope, kind) ON DELETE CASCADE);
        ''')
        expected = json.dumps([self.models.model_id, self.models.dimension])
        row = db.execute("SELECT value FROM metadata WHERE key='embedding'").fetchone()
        if row and row[0] != expected:
            db.close()
            raise ValueError('索引使用了不同的 Embedding 模型或维度，请在新目录重建')
        db.execute("INSERT OR IGNORE INTO metadata VALUES ('embedding', ?)", (expected,))
        db.commit()
        return db

    def _vectors(self, values, count):
        import numpy as np
        vectors = np.asarray(values, dtype=np.float32)
        if vectors.shape != (count, self.models.dimension) or not np.isfinite(vectors).all():
            raise ValueError('Embedding 返回的维度、数量或数值不正确')
        lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
        if (lengths == 0).any():
            raise ValueError('Embedding 返回零向量')
        return vectors / lengths

    def replace(self, scope, kind, chunks):
        # Compute before touching persisted rows: model failures leave the old document intact.
        import hashlib
        payload = json.dumps(chunks, ensure_ascii=False, sort_keys=True)
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        with closing(self._connect()) as db:
            old = db.execute('SELECT fingerprint FROM documents WHERE scope=? AND kind=?',
                             (scope.key(), kind)).fetchone()
            if old and old[0] == fingerprint:
                return False
        if not chunks:
            raise ValueError('不可用空段落替换已有文档')
        vectors = self._vectors(self.models.embed([c['text'] for c in chunks]), len(chunks))
        with closing(self._connect()) as db, db:
            db.execute('DELETE FROM documents WHERE scope=? AND kind=?', (scope.key(), kind))
            db.execute('INSERT INTO documents VALUES (?, ?, ?)', (scope.key(), kind, fingerprint))
            db.executemany('INSERT INTO chunks VALUES (?, ?, ?, ?, ?)', [
                (scope.key(), kind, i, json.dumps(chunk, ensure_ascii=False), vector.astype('<f4').tobytes())
                for i, (chunk, vector) in enumerate(zip(chunks, vectors))])
        return True

    def search(self, scope, query, *, recall_k=12, top_k=3, min_score=.05):
        import numpy as np
        if not 1 <= top_k <= recall_k <= 50:
            raise ValueError('要求 1 <= top_k <= recall_k <= 50')
        with closing(self._connect()) as db:
            rows = db.execute('SELECT passage, vector FROM chunks WHERE scope=? ORDER BY kind, ordinal',
                              (scope.key(),)).fetchall()
        if not rows:
            return []
        retrieval_query = expand_query(query)
        needle = self._vectors(self.models.embed([retrieval_query], query=True), 1)[0]
        vectors = np.asarray([np.frombuffer(row[1], dtype='<f4') for row in rows])
        scores = self._vectors(vectors, len(rows)) @ needle
        passages = [json.loads(row[0]) for row in rows]
        lexical = np.asarray(bm25_scores(retrieval_query, [p['text'] for p in passages]))
        fused = np.zeros(len(rows))
        for ranking in (np.argsort(-scores, kind='stable')[:recall_k],
                        [i for i in np.argsort(-lexical, kind='stable')[:recall_k] if lexical[i] > 0]):
            for rank, i in enumerate(ranking, 1):
                fused[i] += 1 / (60 + rank)
        indices = np.argsort(-fused, kind='stable')[:recall_k]
        candidates = [{**passages[i], 'vector_score': float(scores[i]),
                       'lexical_score': float(lexical[i])} for i in indices]
        ranked = np.asarray(self.models.rerank(retrieval_query, [c['text'] for c in candidates]))
        if ranked.shape != (len(candidates),) or not np.isfinite(ranked).all():
            raise ValueError('重排返回的数量或数值不正确')
        selected, seen, covered = [], set(), set()
        for i in np.argsort(-ranked, kind='stable'):
            candidate = candidates[i]
            if ranked[i] < min_score or candidate['text'] in seen or int(indices[i]) in covered:
                continue
            context, neighbors = source_context(passages, int(indices[i]))
            selected.append({**candidate, **context, 'rerank_score': float(ranked[i])})
            seen.add(candidate['text'])
            covered.update(neighbors)
            if len(selected) == top_k:
                break
        return selected

    def stats(self):
        with closing(self._connect()) as db:
            return {name: db.execute(f'SELECT COUNT(*) FROM {name}').fetchone()[0]
                    for name in ('documents', 'chunks')}

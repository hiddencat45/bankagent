"""Opt-in real embedding/reranker evaluation, with optional configured answer model."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

from bankagent.banking.wealth_contracts import CONTRACTS
from bankagent.banking.wealth_documents import DocumentScope
from bankagent.banking.wealth_embeddings import EMBEDDING_MODEL, RERANK_MODEL
from bankagent.banking.wealth_retrieval import rag_directory, store_for


CASES = [
    ('5811323020', '管理这笔钱的人要收多少报酬？', ('管理费', '管理人收取')),
    ('5811323020', '大家同时要求拿回本金，会怎样处理？', ('巨额赎回', '大额赎回')),
    ('5811323020', '我的钱会投到哪些资产里？', ('投资范围', '投资于', '投资比例')),
    ('5811225439', '买进去后马上就能拿出来吗？', ('最低持有', '7个自然日')),
    ('5811225439', '这笔钱是不是一定不会亏？', ('非保本', '本金损失', '损失全部本金', '不保证')),
    ('5811225439', '发起取钱请求就代表钱到卡里了吗？', ('到账', '确认', '支付')),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=rag_directory())
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--live-model', action='store_true')
    args = parser.parse_args()
    os.environ['BANKAGENT_RAG_DIR'] = str(args.directory)
    os.environ['BANKAGENT_RAG_ENABLED'] = '1'
    store = store_for(str(args.directory))
    report = {'embedding': EMBEDDING_MODEL, 'reranker': RERANK_MODEL,
              'recall_k': 12, 'top_k': 3, 'real_retrieval': True, 'cases': [], 'answers': []}
    for code, question, expected in CASES:
        started = time.monotonic()
        hits = store.search(DocumentScope.from_contract(code, CONTRACTS[code]), question)
        passed = any(term in ''.join(hit['text'].split()) for hit in hits for term in expected)
        report['cases'].append({'code': code, 'question': question, 'passed': passed,
                                'elapsed_seconds': round(time.monotonic() - started, 3), 'hits': hits})
        print(json.dumps({'question': question, 'passed': passed}, ensure_ascii=False), flush=True)
    if args.live_model:
        from desktop.app import desktop_environment
        from bankagent.agent.model_providers import build_model_from_env
        from bankagent.agent.wealth_answer import terms_outcome, finish
        from bankagent.banking.wealth import PRODUCT_BY_CODE
        model = build_model_from_env(desktop_environment())
        if model is None:
            raise RuntimeError('未配置真实问答模型，不能把替身验收当作真实验收')
        for code, question, _ in CASES[:3]:
            raw = terms_outcome(PRODUCT_BY_CODE[code], question, {})
            output = finish(raw, question, model)
            report['answers'].append({'code': code, 'question': question,
                                      'response': output['response'],
                                      'passages': output['result']['data']['passages'],
                                      'generated': '资料摘要' not in output['response']})
    report['passed'] = all(c['passed'] for c in report['cases']) and all(a['generated'] for a in report['answers'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'output': str(args.output)}, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

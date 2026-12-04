"""Prepare local models, import reviewed public documents, and inspect retrieval."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from bankagent.banking.wealth_contracts import CONTRACTS
from bankagent.banking.wealth_documents import DocumentScope, import_chunks, reviewed_chunks
from bankagent.banking.wealth_embeddings import LocalModels, EMBEDDING_MODEL, RERANK_MODEL
from bankagent.banking.wealth_retrieval import rag_directory
from bankagent.banking.wealth_vector_store import VectorStore


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=rag_directory())
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('prepare', help='下载本地 Embedding 与重排模型；对话时不下载')
    build = commands.add_parser('build', help='索引已核验条款，可同时导入随仓库保存的原始 PDF')
    build.add_argument('--product', action='append', choices=sorted(CONTRACTS))
    build.add_argument('--documents', '--pdfs', dest='documents', action='store_true')
    imp = commands.add_parser('import', help='导入与产品核验版本匹配的 PDF、TXT、MD 或 HTML')
    imp.add_argument('--product', required=True, choices=sorted(CONTRACTS))
    imp.add_argument('file', type=Path)
    search = commands.add_parser('search', help='真实向量召回与重排，返回得分和原文位置')
    search.add_argument('--product', required=True, choices=sorted(CONTRACTS))
    search.add_argument('question')
    commands.add_parser('status')
    args = parser.parse_args(argv)
    models = LocalModels(args.directory / 'models', download=args.command == 'prepare')
    store = VectorStore(args.directory / 'documents.sqlite3', models)
    if args.command == 'prepare':
        models.prepare()
        print(json.dumps({'embedding': EMBEDDING_MODEL, 'reranker': RERANK_MODEL}, ensure_ascii=False))
    elif args.command == 'build':
        failed = []
        for code in args.product or CONTRACTS:
            contract = CONTRACTS[code]
            scope = DocumentScope.from_contract(code, contract)
            store.replace(scope, 'reviewed', reviewed_chunks(contract))
            status = {'product': code, 'reviewed': 'indexed'}
            if args.documents:
                paths = list((ROOT / 'docs' / 'evidence' / 'wealth-contracts-20261130').glob(f'{code}.*'))
                if len(paths) == 1:
                    try:
                        chunks = import_chunks(paths[0], scope)
                        store.replace(scope, 'source', chunks)
                        status['source_chunks'] = len(chunks)
                    except ValueError as exc:
                        failed.append(code)
                        status['source_error'] = str(exc)
                else:
                    status['source'] = '本地原文缺失或不唯一，仅索引已核验条款'
            print(json.dumps(status, ensure_ascii=False), flush=True)
        print(json.dumps(store.stats()))
        return 1 if failed else 0
    elif args.command == 'import':
        scope = DocumentScope.from_contract(args.product, CONTRACTS[args.product])
        chunks = import_chunks(args.file, scope)
        updated = store.replace(scope, 'source', chunks)
        print(json.dumps({'updated': updated, 'chunks': len(chunks)}))
    elif args.command == 'search':
        scope = DocumentScope.from_contract(args.product, CONTRACTS[args.product])
        print(json.dumps(store.search(scope, args.question), ensure_ascii=False, indent=2))
    else:
        print(json.dumps({'directory': str(args.directory), 'embedding': EMBEDDING_MODEL,
                          'reranker': RERANK_MODEL, **store.stats()}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Local ONNX embedding and cross-encoder inference; never substitutes hash vectors."""
from functools import cached_property
import threading


EMBEDDING_MODEL = 'BAAI/bge-small-zh-v1.5'
RERANK_MODEL = 'BAAI/bge-reranker-base'


class LocalModels:
    model_id = EMBEDDING_MODEL
    dimension = 512

    def __init__(self, cache_dir, *, download=False):
        self.options = dict(cache_dir=str(cache_dir), threads=4,
                            providers=['CPUExecutionProvider'], local_files_only=not download)
        self.lock = threading.Lock()

    @cached_property
    def embedding(self):
        from fastembed import TextEmbedding
        return TextEmbedding(model_name=EMBEDDING_MODEL, **self.options)

    @cached_property
    def reranker(self):
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        return TextCrossEncoder(model_name=RERANK_MODEL, **self.options)

    def prepare(self):
        self.embedding
        self.reranker

    def embed(self, texts, *, query=False):
        import numpy as np
        from bankagent.agent.progress import checkpoint
        checkpoint()
        with self.lock:
            iterator = self.embedding.query_embed(texts) if query else self.embedding.passage_embed(texts, batch_size=16)
            result = np.asarray(list(iterator), dtype=np.float32)
        checkpoint()
        return result

    def rerank(self, query, texts):
        import numpy as np
        from bankagent.agent.progress import checkpoint
        checkpoint()
        with self.lock:
            logits = np.asarray(list(self.reranker.rerank(query, texts, batch_size=4)), dtype=float)
        checkpoint()
        return 1 / (1 + np.exp(-np.clip(logits, -60, 60)))

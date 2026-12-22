"""IngestionVectorizer 元数据与调用契约测试。"""

from __future__ import annotations

from reqradar.ingestion.vectorizer import IngestionVectorizer, VectorizeInput


class FakeEmbedding:
    model = "knowledge_default:v1"
    signature = "knowledge_default:1024@v1"

    def __init__(self):
        self.calls = []

    def __call__(self, texts):
        self.calls.append(list(texts))
        return [[1.0, 0.0] for _ in texts]


def test_vectorizer_uses_injected_shared_embedding_and_exposes_metadata():
    fn = FakeEmbedding()
    vectorizer = IngestionVectorizer(embedding_fn=fn)
    results = vectorizer.vectorize(
        [VectorizeInput(id="c1", content="alpha"), VectorizeInput(id="c2", content="beta")]
    )
    assert [r.id for r in results] == ["c1", "c2"]
    assert results[0].vector == [1.0, 0.0]
    assert fn.calls == [["alpha", "beta"]]
    assert vectorizer.model == "knowledge_default:v1"
    assert vectorizer.signature == "knowledge_default:1024@v1"


def test_vectorizer_empty_input():
    fn = FakeEmbedding()
    vectorizer = IngestionVectorizer(embedding_fn=fn)
    assert vectorizer.vectorize([]) == []
    assert fn.calls == []

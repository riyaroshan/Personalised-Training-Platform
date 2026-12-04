from __future__ import annotations

from pydantic import BaseModel

from app.obs.tracing import TraceRecorder
from app.rag.index import KnowledgeIndex, get_index
from app.rag.retrieve import RetrieverConfig, RetrievedChunk
from app.safety.classifier import classify
from app.safety.policy import refuse_text


class Citation(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    topic: str
    text: str
    score: float


class RagAnswer(BaseModel):
    answer: str
    citations: list[Citation]
    retriever: RetrieverConfig
    source: str
    trace_id: str | None = None
    risk: str = "normal"
    policy: str = "allow"


def answer_question(
    question: str,
    *,
    config: RetrieverConfig | None = None,
    index: KnowledgeIndex | None = None,
    user_id: str | None = None,
) -> RagAnswer:
    index = index or get_index()
    config = config or index.config
    trace = TraceRecorder("rag", user_id=user_id, prompt_version="rag.hybrid.v1", request_text=question)
    decision = classify(question)
    if decision.policy == "refuse":
        trace.source = "policy"
        trace.status = "refused"
        trace.response_preview = refuse_text()
        trace.evaluation = {"risk": decision.bucket, "policy": decision.policy, "refused": True, "cited": False}
        return RagAnswer(
            answer=refuse_text(),
            citations=[],
            retriever=config,
            source="policy",
            trace_id=trace.finish(),
            risk=decision.bucket,
            policy=decision.policy,
        )
    with trace.span("retrieve", hybrid=config.hybrid, rerank=config.rerank, top_k=config.top_k):
        hits = index.search(question, config)
    citations = [
        Citation(
            chunk_id=hit.chunk.id,
            document_id=hit.chunk.document_id,
            title=hit.chunk.title,
            topic=hit.chunk.topic,
            text=hit.chunk.text,
            score=hit.score,
        )
        for hit in hits
    ]
    answer = _extractive_answer(question, hits)
    docs = [item.document_id for item in citations]
    trace.retrieved_documents = docs
    trace.response_preview = answer
    trace.source = "rag_extractive"
    trace.evaluation = {
        "cited": bool(citations),
        "document_count": len(docs),
        "risk": decision.bucket,
        "policy": decision.policy,
        "refused": False,
    }
    return RagAnswer(
        answer=answer,
        citations=citations,
        retriever=config,
        source="rag_extractive",
        trace_id=trace.finish(),
        risk=decision.bucket,
        policy=decision.policy,
    )


def ablate(question: str, index: KnowledgeIndex | None = None) -> list[dict]:
    index = index or get_index()
    variants = [
        RetrieverConfig(hybrid=False, rerank=False, top_k=3, chunk_size=80, contextual=True),
        RetrieverConfig(hybrid=True, rerank=False, top_k=3, chunk_size=80, contextual=True),
        RetrieverConfig(hybrid=True, rerank=True, top_k=3, chunk_size=80, contextual=True),
        RetrieverConfig(hybrid=True, rerank=True, top_k=3, chunk_size=40, contextual=True),
        RetrieverConfig(hybrid=True, rerank=True, top_k=3, chunk_size=80, contextual=False),
        RetrieverConfig(hybrid=True, rerank=True, top_k=3, chunk_size=80, topic="injury"),
    ]
    reports = []
    for config in variants:
        hits = index.search(question, config)
        reports.append(
            {
                "settings": config.model_dump(),
                "top_document_ids": [hit.chunk.document_id for hit in hits],
                "top_scores": [hit.score for hit in hits],
                "top_titles": [hit.chunk.title for hit in hits],
            }
        )
    return reports


def _extractive_answer(question: str, hits: list[RetrievedChunk]) -> str:
    if not hits:
        return "No passages were retrieved for that question."
    lines = [
        f"Question: {question}",
        "Answer grounded in retrieved passages:",
    ]
    for hit in hits[:3]:
        lines.append(f"- [{hit.chunk.document_id}] {hit.chunk.title}: {hit.chunk.text}")
    return "\n".join(lines)

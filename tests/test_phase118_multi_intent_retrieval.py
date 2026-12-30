"""Phase 118 tests for conservative multi-intent decomposition and merging."""

from __future__ import annotations

import unittest

from backend.multi_intent_retrieval import decompose_query, merge_retrieved_chunks, retrieve_multi_intent
from backend.rag_context import RetrievedChunk


def chunk(chunk_id: str, score: float, *, doc: str = "doc", index: int = 0) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        document_id=doc,
        title=doc,
        original_filename=f"{doc}.pdf",
        chunk_index=index,
        page_number=None,
        section_heading=None,
        content=f"Evidence for {chunk_id}",
        similarity_score=score,
    )


class TestMultiIntentRetrieval(unittest.TestCase):
    def test_single_intent_preserves_original_query(self) -> None:
        query = "How many annual PTO days do employees receive?"
        self.assertEqual(decompose_query(query), [query])

    def test_two_explicit_questions_are_split(self) -> None:
        self.assertEqual(
            decompose_query("How many PTO days are available, and how do I apply for leave?"),
            ["How many PTO days are available", "how do I apply for leave?"],
        )

    def test_semicolon_three_intents_are_bounded(self) -> None:
        self.assertEqual(
            decompose_query("How many PTO days are available; how do I apply for leave; when is approval needed?"),
            [
                "How many PTO days are available",
                "how do I apply for leave",
                "when is approval needed?",
            ],
        )

    def test_ambiguous_and_clause_is_not_split(self) -> None:
        query = "Explain the leave policy and its eligibility conditions for full-time employees."
        self.assertEqual(decompose_query(query), [query])

    def test_explanatory_comma_clause_is_not_split(self) -> None:
        query = "I have a headache, can I take sick leave?"
        self.assertEqual(decompose_query(query), [query])

    def test_too_many_intents_fall_back_to_original(self) -> None:
        query = "PTO balance; how do I apply; when is approval; who approves?"
        self.assertEqual(decompose_query(query), [query])

    def test_merge_deduplicates_and_sorts_stably(self) -> None:
        merged = merge_retrieved_chunks(
            [[chunk("b", 0.7, doc="z", index=2), chunk("a", 0.8)],
             [chunk("b", 0.9, doc="z", index=2), chunk("c", 0.8, doc="a", index=1)]],
            limit=5,
        )
        self.assertEqual([item.chunk_id for item in merged], ["b", "c", "a"])
        self.assertEqual(merged[0].similarity_score, 0.9)

    def test_merge_enforces_limit(self) -> None:
        merged = merge_retrieved_chunks([[chunk("a", 0.9), chunk("b", 0.8)]], limit=1)
        self.assertEqual([item.chunk_id for item in merged], ["a"])

    def test_partial_intent_failure_preserves_successful_evidence(self) -> None:
        class FakeRetriever:
            def __init__(self) -> None:
                self.calls = []

            def retrieve(self, _session, query, *, top_k, min_similarity):
                self.calls.append((query, top_k, min_similarity))
                if query.startswith("how do I"):
                    raise RuntimeError("synthetic retrieval outage")
                return [chunk("pto", 0.91)]

        retriever = FakeRetriever()
        merged, queries, failures = retrieve_multi_intent(
            retriever,
            object(),
            "How many PTO days are available; how do I apply for leave?",
            top_k=4,
            min_similarity=0.2,
        )
        self.assertEqual(len(queries), 2)
        self.assertEqual(failures, [1])
        self.assertEqual([item.chunk_id for item in merged], ["pto"])
        self.assertEqual(len(retriever.calls), 2)

    def test_all_intent_failures_are_not_hidden_as_empty_evidence(self) -> None:
        class BrokenRetriever:
            def retrieve(self, _session, _query, *, top_k, min_similarity):
                raise RuntimeError("synthetic total outage")

        with self.assertRaisesRegex(RuntimeError, "synthetic total outage"):
            retrieve_multi_intent(
                BrokenRetriever(),
                object(),
                "How many PTO days are available; how do I apply for leave?",
                top_k=4,
                min_similarity=0.2,
            )


if __name__ == "__main__":
    unittest.main()

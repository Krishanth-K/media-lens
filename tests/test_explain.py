"""
Unit tests for the Phase 6 LLM Explainability Layer.

Tests cover:
- prompt.build_prompt() — pure string logic, no LLM call needed
- explain_event.explain_event() — with a mocked Gemini call
- explain_event.explain_all_events() — with a mocked pipeline
"""

import json
import unittest
from unittest.mock import MagicMock, patch


class TestBuildPrompt(unittest.TestCase):
    """Tests for explain/prompt.py — pure string logic, no external dependencies."""

    def setUp(self):
        from neutral_news.explain.prompt import build_prompt
        self.build_prompt = build_prompt

    def _make_quote_distribution(self, sources, counts_per_source=None):
        """Helper to construct a minimal quote_distribution dict."""
        by_source = {}
        for src in sources:
            counts = counts_per_source.get(src, {}) if counts_per_source else {}
            total = sum(counts.values())
            by_source[src] = {
                "total_quotes": total,
                "counts": counts,
                "proportions": {k: v / total if total else 0.0 for k, v in counts.items()},
                "dominant_role": max(counts, key=counts.get) if counts else None,
                "omitted_roles": [r for r in ["government", "opposition", "expert"] if counts.get(r, 0) == 0],
                "quotes": [],
            }
        return {"sources_analyzed": sources, "total_quotes": sum(d["total_quotes"] for d in by_source.values()), "by_source": by_source}

    def _make_missing_context(self, sources, entity_sets=None):
        """Helper to construct a minimal missing_context dict."""
        entity_sets = entity_sets or {src: set() for src in sources}
        universal = set()
        for ents in entity_sets.values():
            universal.update(ents)
        missing_by_source = {}
        for src in sources:
            present = sorted(entity_sets.get(src, set()))
            missing = sorted(universal - entity_sets.get(src, set()))
            missing_by_source[src] = {
                "present_count": len(present),
                "missing_count": len(missing),
                "missing_entities": missing,
                "present_entities": present,
            }
        return {"sources_analyzed": sources, "universal_entity_count": len(universal), "missing_by_source": missing_by_source}

    def test_prompt_contains_event_title(self):
        qd = self._make_quote_distribution(["The Hindu", "ToI"])
        mc = self._make_missing_context(["The Hindu", "ToI"])
        prompt = self.build_prompt("Budget 2025 Coverage", qd, mc)
        self.assertIn("Budget 2025 Coverage", prompt)

    def test_prompt_contains_source_names(self):
        qd = self._make_quote_distribution(["The Hindu", "ToI"])
        mc = self._make_missing_context(["The Hindu", "ToI"])
        prompt = self.build_prompt("Test Event", qd, mc)
        self.assertIn("The Hindu", prompt)
        self.assertIn("ToI", prompt)

    def test_prompt_contains_instructions(self):
        qd = self._make_quote_distribution(["Source A"])
        mc = self._make_missing_context(["Source A"])
        prompt = self.build_prompt("Test", qd, mc)
        self.assertIn("neutral", prompt.lower())
        self.assertIn("bias", prompt.lower())  # The rule "do NOT use the word bias"

    def test_prompt_with_quotes_shows_counts(self):
        qd = self._make_quote_distribution(
            ["The Hindu", "ToI"],
            {"The Hindu": {"government": 3, "opposition": 1}, "ToI": {"expert": 5}}
        )
        mc = self._make_missing_context(["The Hindu", "ToI"])
        prompt = self.build_prompt("Test Event", qd, mc)
        self.assertIn("The Hindu", prompt)
        self.assertIn("3", prompt)  # government count

    def test_prompt_missing_context_filters_single_source_entities(self):
        """Entities mentioned by only 1 source should NOT appear in the missing context section."""
        qd = self._make_quote_distribution(["Source A", "Source B"])
        # Only Source A mentions "UniqueEntity" — should be filtered
        mc = self._make_missing_context(
            ["Source A", "Source B"],
            {"Source A": {"UniqueEntity", "SharedEntity"}, "Source B": {"SharedEntity"}}
        )
        prompt = self.build_prompt("Test", qd, mc)
        # "UniqueEntity" is only in Source A, so it won't appear as notable missing
        # "SharedEntity" is in both — neither is missing from both — no missing context note
        self.assertNotIn("UniqueEntity", prompt.split("MISSING CONTEXT")[1] if "MISSING CONTEXT" in prompt else prompt)

    def test_prompt_empty_quote_distribution(self):
        """Prompt should gracefully handle events with no quotes."""
        qd = {"sources_analyzed": [], "total_quotes": 0, "by_source": {}}
        mc = {"sources_analyzed": [], "universal_entity_count": 0, "missing_by_source": {}}
        prompt = self.build_prompt("Empty Event", qd, mc)
        self.assertIn("Empty Event", prompt)
        self.assertIn("No quote data", prompt)

    def test_prompt_returns_string(self):
        qd = self._make_quote_distribution(["A", "B"])
        mc = self._make_missing_context(["A", "B"])
        result = self.build_prompt("Event", qd, mc)
        self.assertIsInstance(result, str)
        self.assertGreater(len(result), 100)


class TestExplainEvent(unittest.TestCase):
    """Tests for explain_event.explain_event() with mocked LLM and DB calls."""

    def _make_conn(self, explanation_text=None, event_title="Test Event"):
        """Create a mock psycopg connection."""
        conn = MagicMock()
        cursor = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor

        # Mock title fetch
        cursor.fetchone.side_effect = [
            (event_title,),  # _get_event_title
            None,            # get_event_explanation (no existing)
        ]
        return conn, cursor

    @patch("neutral_news.explain.explain_event.get_event_explanation", return_value=None)
    @patch("neutral_news.explain.explain_event.get_event_analysis")
    @patch("neutral_news.explain.explain_event.get_llm")
    @patch("neutral_news.explain.explain_event.upsert_event_explanation")
    def test_explain_event_generates_and_persists(
        self, mock_upsert, mock_get_llm, mock_analysis, mock_get_expl
    ):
        """explain_event() should call the LLM and upsert the result."""
        from neutral_news.explain.explain_event import explain_event

        mock_llm = MagicMock()
        mock_llm.generate_explanation.return_value = "Mocked explanation text."
        mock_get_llm.return_value = mock_llm

        # Provide enough analysis data for 2+ sources
        mock_analysis.return_value = {
            "quote_distribution": {
                "sources_analyzed": ["The Hindu", "ToI"],
                "total_quotes": 5,
                "by_source": {
                    "The Hindu": {"total_quotes": 3, "counts": {"government": 3}, "proportions": {"government": 1.0}, "dominant_role": "government", "omitted_roles": [], "quotes": []},
                    "ToI": {"total_quotes": 2, "counts": {"expert": 2}, "proportions": {"expert": 1.0}, "dominant_role": "expert", "omitted_roles": [], "quotes": []},
                }
            },
            "missing_context": {
                "sources_analyzed": ["The Hindu", "ToI"],
                "universal_entity_count": 2,
                "missing_by_source": {
                    "The Hindu": {"present_count": 1, "missing_count": 1, "missing_entities": ["Entity B"], "present_entities": ["Entity A"]},
                    "ToI": {"present_count": 1, "missing_count": 1, "missing_entities": ["Entity A"], "present_entities": ["Entity B"]},
                }
            }
        }

        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = ("Test Event",)

        result = explain_event("test-uuid", conn=conn)

        self.assertEqual(result, "Mocked explanation text.")
        mock_llm.generate_explanation.assert_called_once()
        mock_upsert.assert_called_once()

    @patch("neutral_news.explain.explain_event.get_event_explanation", return_value="Existing explanation.")
    def test_explain_event_skips_if_exists(self, mock_get_expl):
        """explain_event() should return existing explanation and skip LLM call."""
        from neutral_news.explain.explain_event import explain_event

        conn = MagicMock()
        result = explain_event("test-uuid", conn=conn, force=False)

        self.assertEqual(result, "Existing explanation.")

    @patch("neutral_news.explain.explain_event.get_event_explanation", return_value="Existing explanation.")
    @patch("neutral_news.explain.explain_event.get_event_analysis")
    @patch("neutral_news.explain.explain_event.get_llm")
    @patch("neutral_news.explain.explain_event.upsert_event_explanation")
    def test_explain_event_force_regenerates(self, mock_upsert, mock_get_llm, mock_analysis, mock_get_expl):
        """explain_event(force=True) should regenerate even when explanation exists."""
        from neutral_news.explain.explain_event import explain_event

        mock_llm = MagicMock()
        mock_llm.generate_explanation.return_value = "New explanation."
        mock_get_llm.return_value = mock_llm

        mock_analysis.return_value = {
            "quote_distribution": {
                "sources_analyzed": ["A", "B"],
                "total_quotes": 2,
                "by_source": {
                    "A": {"total_quotes": 1, "counts": {}, "proportions": {}, "dominant_role": None, "omitted_roles": [], "quotes": []},
                    "B": {"total_quotes": 1, "counts": {}, "proportions": {}, "dominant_role": None, "omitted_roles": [], "quotes": []},
                }
            },
            "missing_context": {"sources_analyzed": ["A", "B"], "universal_entity_count": 0, "missing_by_source": {}}
        }

        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = ("Test Event",)

        result = explain_event("test-uuid", conn=conn, force=True)

        self.assertEqual(result, "New explanation.")
        mock_llm.generate_explanation.assert_called_once()

    @patch("neutral_news.explain.explain_event.get_event_explanation", return_value=None)
    @patch("neutral_news.explain.explain_event.get_event_analysis")
    def test_explain_event_skips_single_source(self, mock_analysis, mock_get_expl):
        """explain_event() should skip events with fewer than 2 sources."""
        from neutral_news.explain.explain_event import explain_event

        mock_analysis.return_value = {
            "quote_distribution": {
                "sources_analyzed": ["The Hindu"],  # only 1 source
                "total_quotes": 1,
                "by_source": {"The Hindu": {"total_quotes": 1, "counts": {}, "proportions": {}, "dominant_role": None, "omitted_roles": [], "quotes": []}}
            },
            "missing_context": {"sources_analyzed": ["The Hindu"], "universal_entity_count": 0, "missing_by_source": {}}
        }

        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = ("Test Event",)

        result = explain_event("test-uuid", conn=conn)
        self.assertIsNone(result)


class TestExplainAllEvents(unittest.TestCase):
    """Tests for explain_event.explain_all_events() batch persistence and error isolation."""

    @patch("neutral_news.explain.explain_event.get_events_needing_explanation")
    @patch("neutral_news.explain.explain_event.explain_event")
    def test_batches_and_commits_persistently(self, mock_explain_event, mock_get_events):
        """explain_all_events() should process in batches of 25 and commit after each batch."""
        from neutral_news.explain.explain_event import explain_all_events

        # 60 events -> batches of 25 should yield 3 batches: 25, 25, 10
        mock_events = [{"id": f"event-{i}", "title": f"Event {i}"} for i in range(60)]
        mock_get_events.return_value = mock_events
        mock_explain_event.return_value = "Mock explanation."

        conn = MagicMock()
        generated = explain_all_events(conn=conn, batch_size=25)

        self.assertEqual(generated, 60)
        self.assertEqual(mock_explain_event.call_count, 60)
        # conn.commit() must be called for each of the 3 batches
        self.assertEqual(conn.commit.call_count, 3)

    @patch("neutral_news.explain.explain_event.get_events_needing_explanation")
    @patch("neutral_news.explain.explain_event.explain_event")
    def test_savepoint_isolates_single_event_failure(self, mock_explain_event, mock_get_events):
        """A single event error should not roll back the entire batch or prevent batch commit."""
        from neutral_news.explain.explain_event import explain_all_events

        mock_events = [
            {"id": "ev-1", "title": "Event 1"},
            {"id": "ev-2", "title": "Event 2"},
            {"id": "ev-3", "title": "Event 3"},
        ]
        mock_get_events.return_value = mock_events

        # Event 2 raises an exception
        def side_effect(event_id, **kwargs):
            if event_id == "ev-2":
                raise RuntimeError("LLM rate limit or connection dropped")
            return "Generated explanation."

        mock_explain_event.side_effect = side_effect

        conn = MagicMock()
        generated = explain_all_events(conn=conn, batch_size=25)

        # 2 events succeeded, 1 failed
        self.assertEqual(generated, 2)
        # conn.transaction() context manager was used to isolate each event
        self.assertEqual(conn.transaction.call_count, 3)
        # conn.commit() was still executed to persist the successful ones in the batch
        conn.commit.assert_called_once()

    @patch("neutral_news.explain.explain_event.get_events_needing_explanation")
    @patch("neutral_news.explain.explain_event.explain_event")
    def test_respects_limit(self, mock_explain_event, mock_get_events):
        """explain_all_events() should stop once limit is reached."""
        from neutral_news.explain.explain_event import explain_all_events

        mock_events = [{"id": f"event-{i}", "title": f"Event {i}"} for i in range(50)]
        mock_get_events.return_value = mock_events
        mock_explain_event.return_value = "Mock explanation."

        conn = MagicMock()
        generated = explain_all_events(conn=conn, limit=10, batch_size=25)

        self.assertEqual(generated, 10)
        self.assertEqual(mock_explain_event.call_count, 10)
        conn.commit.assert_called_once()


class TestGetEventsNeedingExplanation(unittest.TestCase):
    """Tests for db.articles.get_events_needing_explanation query helper."""

    def test_query_filtering_and_parameters(self):
        from neutral_news.db.articles import get_events_needing_explanation

        conn = MagicMock()
        cursor = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [
            ("uuid-1", "Title 1", 3, "2026-10-12"),
            ("uuid-2", "Title 2", 2, "2026-10-12"),
        ]

        # 1. Unforced with limit
        results = get_events_needing_explanation(conn=conn, force=False, limit=10, min_sources=2)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["id"], "uuid-1")
        self.assertEqual(results[0]["source_count"], 3)

        executed_sql, params = cursor.execute.call_args[0]
        self.assertIn("WHERE ee.event_id IS NULL", executed_sql)
        self.assertIn("LIMIT %s", executed_sql)
        self.assertEqual(params, (2, 10))

        # 2. Forced without limit
        get_events_needing_explanation(conn=conn, force=True, min_sources=3)
        executed_sql, params = cursor.execute.call_args[0]
        self.assertNotIn("WHERE ee.event_id IS NULL", executed_sql)
        self.assertNotIn("LIMIT %s", executed_sql)
        self.assertEqual(params, (3,))


if __name__ == "__main__":
    unittest.main()

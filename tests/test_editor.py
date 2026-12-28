"""@editor の Grounding 補強とキー階層フォールバックのテスト。"""
from __future__ import annotations

import os
import unittest
from datetime import UTC, datetime
from unittest import mock

import agents.editor as editor
from agents.scout import Article


def _article(needs_grounding: bool = False, fact_sheet: str = "") -> Article:
    return Article(
        title="Test title",
        url="https://example.com/a",
        summary="summary text",
        published_at=datetime.now(UTC),
        source="TestSource",
        clean_summary_len=len("summary text"),
        needs_grounding=needs_grounding,
        fact_sheet=fact_sheet,
    )


class _FakeResponse:
    def __init__(self, text: str | None) -> None:
        self.text = text
        self.candidates = []


class _FakeModels:
    def __init__(self, side_effect) -> None:
        self.side_effect = side_effect
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        result = self.side_effect(len(self.calls), kwargs)
        if isinstance(result, Exception):
            raise result
        return result


class _FakeClient:
    def __init__(self, side_effect) -> None:
        self.models = _FakeModels(side_effect)


class _HttpError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(f"http {code}")
        self.code = code


class EnrichGroundingTests(unittest.TestCase):
    def test_only_flagged_articles_are_enriched(self) -> None:
        flagged = _article(needs_grounding=True)
        plain = _article(needs_grounding=False)
        client = _FakeClient(lambda n, kw: _FakeResponse("fact sheet"))

        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "paid"}, clear=False),
            mock.patch.object(editor, "create_client", return_value=client),
        ):
            editor.enrich_articles_with_grounding([flagged, plain], {"grounding_model": "gemini-helium"})

        self.assertEqual(flagged.fact_sheet, "fact sheet")
        self.assertEqual(plain.fact_sheet, "")
        self.assertEqual(len(client.models.calls), 1)

    def test_failure_is_swallowed(self) -> None:
        flagged = _article(needs_grounding=True)
        client = _FakeClient(lambda n, kw: _HttpError(500))

        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "paid"}, clear=False),
            mock.patch.object(editor, "create_client", return_value=client),
        ):
            editor.enrich_articles_with_grounding([flagged], {})

        self.assertEqual(flagged.fact_sheet, "")


class KeyFallbackTests(unittest.TestCase):
    def _run(self, env: dict, side_effect):
        client = _FakeClient(side_effect)
        meta = {"editor_model": "gemini-helium", "editor_thinking_level": "low"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(editor, "_load_meta", return_value=meta),
            mock.patch.object(editor, "_load_recent_srt", return_value=""),
            mock.patch.object(editor, "create_client", return_value=client),
            mock.patch.object(editor.time, "sleep", return_value=None),
        ):
            result = editor.generate_headline_and_body([_article()])
        return result, client

    def test_free_429_falls_back_to_paid(self) -> None:
        def side_effect(n, kw):
            if n == 1:
                return _HttpError(429)
            return _FakeResponse("ヘッドライン:\nH\n本文:\nB また明日お会いしましょう")

        result, client = self._run(
            {"GEMINI_API_KEY": "paid", "GEMINI_API_KEY_FREE": "free"},
            side_effect,
        )
        self.assertEqual(result[0], "H")
        self.assertEqual(len(client.models.calls), 2)

    def test_400_fails_immediately(self) -> None:
        def side_effect(n, kw):
            return _HttpError(400)

        with self.assertRaises(_HttpError):
            self._run(
                {"GEMINI_API_KEY": "paid", "GEMINI_API_KEY_FREE": "free"},
                side_effect,
            )

    def test_unset_free_uses_paid_only(self) -> None:
        def side_effect(n, kw):
            return _FakeResponse("ヘッドライン:\nH\n本文:\nB また明日お会いしましょう")

        result, client = self._run({"GEMINI_API_KEY": "paid"}, side_effect)
        self.assertEqual(result[0], "H")
        self.assertEqual(len(client.models.calls), 1)


class FactSheetPromptTests(unittest.TestCase):
    def test_fact_sheet_included_in_prompt(self) -> None:
        captured: list[str] = []

        def side_effect(n, kw):
            captured.append(kw["contents"])
            return _FakeResponse("ヘッドライン:\nH\n本文:\nB また明日お会いしましょう")

        client = _FakeClient(side_effect)
        meta = {"editor_model": "gemini-helium"}
        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "paid"}, clear=True),
            mock.patch.object(editor, "_load_meta", return_value=meta),
            mock.patch.object(editor, "_load_recent_srt", return_value=""),
            mock.patch.object(editor, "create_client", return_value=client),
        ):
            editor.generate_headline_and_body([_article(fact_sheet="FACT-XYZ")])

        self.assertIn("FACT-XYZ", captured[0])
        self.assertIn("補足ファクト", captured[0])


if __name__ == "__main__":
    unittest.main()

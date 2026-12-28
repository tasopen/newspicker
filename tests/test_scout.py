"""@scout のフィード取得がタイムアウト付きで行われることの回帰テスト。"""
from __future__ import annotations

import unittest
from unittest import mock

import agents.scout as scout


class FetchFeedBytesTests(unittest.TestCase):
    def test_passes_timeout_and_raises_for_http_error(self) -> None:
        response = mock.Mock()
        response.content = b"<rss/>"
        response.raise_for_status.return_value = None

        with mock.patch.object(scout.requests, "get", return_value=response) as get:
            data = scout._fetch_feed_bytes("https://example.com/feed", timeout=7.5)

        self.assertEqual(data, b"<rss/>")
        _, kwargs = get.call_args
        self.assertEqual(kwargs["timeout"], 7.5)
        self.assertIn("User-Agent", kwargs["headers"])
        response.raise_for_status.assert_called_once()

    def test_default_timeout_is_finite(self) -> None:
        self.assertIsInstance(scout.DEFAULT_REQUEST_TIMEOUT_SEC, float)
        self.assertGreater(scout.DEFAULT_REQUEST_TIMEOUT_SEC, 0)


class CollectTimeoutTests(unittest.TestCase):
    def test_collect_uses_configured_timeout_and_skips_duplicate_urls(self) -> None:
        config = {
            "keywords": [],
            "rss_feeds": [
                {"name": "A", "url": "https://example.com/a"},
                {"name": "A-dup", "url": "https://example.com/a"},
            ],
            "selection": {
                "max_articles": 5,
                "hours_lookback": 24,
                "max_per_source": 3,
                "request_timeout_sec": 3,
            },
        }

        calls: list[tuple[str, float]] = []

        def fake_fetch(feed_cfg, hours, timeout=scout.DEFAULT_REQUEST_TIMEOUT_SEC):
            calls.append((feed_cfg["url"], timeout))
            return []

        with (
            mock.patch.object(scout, "_load_config", return_value=config),
            mock.patch.object(scout, "_load_seen_urls", return_value=set()),
            mock.patch.object(scout, "fetch_rss", side_effect=fake_fetch),
            mock.patch.object(scout.time, "sleep", return_value=None),
        ):
            scout.collect()

        # 重複 URL は 1 回だけ取得され、timeout が config から渡る
        self.assertEqual(calls, [("https://example.com/a", 3.0)])


class StripHtmlTests(unittest.TestCase):
    def test_strips_tags_and_unescapes(self) -> None:
        raw = "<p>Hello <a href='x'>world</a> &amp; <img src='y'/></p>"
        self.assertEqual(scout._strip_html(raw), "Hello world &")

    def test_empty_returns_empty(self) -> None:
        self.assertEqual(scout._strip_html(""), "")


class GroundingFlagTests(unittest.TestCase):
    def _run_collect(self, summaries: list[str], selection_extra: dict | None = None):
        from datetime import UTC, datetime

        config = {
            "keywords": [],
            "rss_feeds": [{"name": "A", "url": "https://example.com/a"}],
            "selection": {
                "max_articles": 10,
                "hours_lookback": 24,
                "max_per_source": 10,
                "request_timeout_sec": 3,
                **(selection_extra or {}),
            },
        }
        now = datetime.now(UTC)
        articles = [
            scout.Article(
                title=f"t{i}",
                url=f"https://example.com/{i}",
                summary=s,
                published_at=now,
                source="A",
                clean_summary_len=len(s),
            )
            for i, s in enumerate(summaries)
        ]

        with (
            mock.patch.object(scout, "_load_config", return_value=config),
            mock.patch.object(scout, "_load_seen_urls", return_value=set()),
            mock.patch.object(scout, "fetch_rss", return_value=articles),
            mock.patch.object(scout.time, "sleep", return_value=None),
        ):
            return scout.collect()

    def test_flags_short_summaries(self) -> None:
        selected = self._run_collect(["short", "x" * 400])
        self.assertTrue(selected[0].needs_grounding)
        self.assertFalse(selected[1].needs_grounding)

    def test_cap_keeps_shortest(self) -> None:
        selected = self._run_collect(
            ["a" * 100, "b" * 50, "c" * 80],
            {"grounding_max_articles": 2},
        )
        flagged = [a for a in selected if a.needs_grounding]
        self.assertEqual(len(flagged), 2)
        self.assertEqual({a.clean_summary_len for a in flagged}, {50, 80})


if __name__ == "__main__":
    unittest.main()

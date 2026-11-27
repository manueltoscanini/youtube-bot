import io
import json
import tempfile
import unittest
from pathlib import Path

from viral_intel.analyzer import build_teardown_prompt, render_markdown_report
from viral_intel.extractor import detect_platform, parse_vtt
from viral_intel.ideator import generate_ideas_from_analyses
from viral_intel.llm import LLMClient, extract_json
from viral_intel.radar import baseline_confidence, classify_outlier, is_seen, load_channel_sources, score_outliers


class _FakeHTTPResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ViralIntelTests(unittest.TestCase):
    def test_detect_platform(self):
        self.assertEqual(detect_platform("https://www.instagram.com/p/DfpHUNFiKke/"), "instagram")
        self.assertEqual(detect_platform("https://www.tiktok.com/@creator/video/123"), "tiktok")
        self.assertEqual(detect_platform("https://www.youtube.com/shorts/abc123"), "youtube_shorts")
        self.assertEqual(detect_platform("https://www.youtube.com/watch?v=abc123"), "youtube")
        self.assertEqual(detect_platform("C:/tmp/video.mp4"), "local")

    def test_vtt_dedup_rolling_captions(self):
        sample = (
            "WEBVTT\n\n"
            "00:00:00.000 --> 00:00:01.000\n"
            "<c>What if a</c>\n\n"
            "00:00:01.000 --> 00:00:02.500\n"
            "What if a black hole entered our solar system?\n\n"
            "00:00:02.500 --> 00:00:03.500\n"
            "What if a black hole entered our solar system?\n\n"
            "00:00:03.600 --> 00:00:06.000\n"
            "You wouldn't even see it coming.\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub.vtt"
            p.write_text(sample, encoding="utf-8")
            segs = parse_vtt(p)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["text"], "What if a black hole entered our solar system?")
        self.assertEqual(segs[0]["end"], 3.5)
        self.assertEqual(segs[1]["text"], "You wouldn't even see it coming.")

    def test_outlier_scoring_uses_median_and_separates_formats(self):
        entries = [
            # 10 shorts with median 10,000 and one 85,000 mega-outlier (8.5x)
            *[
                {
                    "id": f"s{i}",
                    "url": f"https://www.youtube.com/shorts/s{i}",
                    "title": f"Short {i}",
                    "creator": "SpaceGuy",
                    "platform": "youtube_shorts",
                    "views": 10000,
                    "duration_seconds": 45,
                    "is_short": True,
                    "source_url": "https://www.youtube.com/@SpaceGuy/shorts",
                }
                for i in range(9)
            ],
            {
                "id": "s_viral",
                "url": "https://www.youtube.com/shorts/s_viral",
                "title": "Black Hole Sound",
                "creator": "SpaceGuy",
                "platform": "youtube_shorts",
                "views": 85000,
                "duration_seconds": 50,
                "is_short": True,
                "source_url": "https://www.youtube.com/@SpaceGuy/shorts",
            },
            # Long video (>90s) should be filtered out by max_duration_seconds=90
            {
                "id": "long1",
                "url": "https://www.youtube.com/watch?v=long1",
                "title": "1 Hour Documentary",
                "creator": "SpaceGuy",
                "platform": "youtube",
                "views": 500000,
                "duration_seconds": 3600,
                "is_short": False,
                "source_url": "https://www.youtube.com/@SpaceGuy/videos",
            },
        ]
        report = score_outliers(entries, min_score=2.0, max_duration_seconds=90)
        self.assertEqual(report["total_outliers"], 1)
        top = report["outliers"][0]
        self.assertEqual(top["id"], "s_viral")
        self.assertEqual(top["baseline_views"], 10000.0)
        self.assertEqual(top["outlier_score"], 8.5)
        self.assertEqual(top["outlier_tier"], "huge")
        self.assertEqual(top["baseline_confidence"], "medium")
        self.assertEqual(classify_outlier(2.5), "strong")
        self.assertEqual(baseline_confidence(25), "high")

    def test_extract_json_strips_fences(self):
        raw = 'Here is JSON:\n```json\n{"a": 1, "b": "ok"}\n```'
        self.assertEqual(extract_json(raw), {"a": 1, "b": "ok"})
        tricky = 'Note {ignore me} then real payload: {"hook": "Wait", "score": 90,}'
        self.assertEqual(extract_json(tricky), {"hook": "Wait", "score": 90})

    def test_llm_client_openrouter_and_azure_shapes(self):
        captured = {}

        def fake_open(req, timeout=30):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.header_items())
            captured["body"] = json.loads(req.data.decode("utf-8"))
            resp = {"choices": [{"message": {"content": '{"ok": true}'}}]}
            return _FakeHTTPResp(json.dumps(resp).encode("utf-8"))

        client = LLMClient(
            provider="openrouter",
            model="baidu/ernie-5.5-flash-preview:free",
            api_key="test-key",
            opener=fake_open,
            sleep=lambda _: None,
        )
        res = client.complete("hello", expect_json=True)
        self.assertEqual(res["json"], {"ok": True})
        self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(captured["body"]["model"], "baidu/ernie-5.5-flash-preview:free")
        self.assertEqual(captured["body"]["reasoning"], {"effort": "low"})

        azure_client = LLMClient(
            provider="azure",
            model="gpt-5.4-mini",
            api_key="az-key",
            opener=fake_open,
            sleep=lambda _: None,
        )
        azure_client.endpoint = "https://example.openai.azure.com"
        res2 = azure_client.complete("hello azure", expect_json=True)
        self.assertEqual(res2["json"], {"ok": True})
        self.assertIn("/openai/deployments/gpt-5.4-mini/chat/completions", captured["url"])
        self.assertIn("max_completion_tokens", captured["body"])
        self.assertNotIn("max_tokens", captured["body"])

    def test_ideator_filters_duplicate_titles(self):
        def fake_open(req, timeout=30):
            ideas = {
                "ideas": [
                    {
                        "topic": "TON 618 Black Hole",
                        "title": "The Monstrous Black Hole TON 618",
                        "hook": "One black hole weighs 66 billion suns.",
                        "hook_pattern": "Surprising Statistic",
                        "angle": "Scale shock",
                        "inspired_by_url": "https://example.com/1",
                        "estimated_viral_score": 90,
                    },
                    {
                        "topic": "Bootes Void Silence",
                        "title": "The Emptiest Region In The Entire Cosmos",
                        "hook": "What if 330 million light years held almost nothing?",
                        "hook_pattern": "What-If",
                        "angle": "Cosmic dread",
                        "inspired_by_url": "https://example.com/1",
                        "estimated_viral_score": 92,
                    },
                ]
            }
            return _FakeHTTPResp(json.dumps({"choices": [{"message": {"content": json.dumps(ideas)}}]}).encode())

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ch = root / "channels" / "cosmobite"
            ch.mkdir(parents=True)
            (ch / "catalog.json").write_text(
                json.dumps([{"title": "The Monstrous Black Hole TON 618"}]),
                encoding="utf-8",
            )
            llm = LLMClient(provider="openrouter", model="openrouter/free", api_key="k", opener=fake_open, sleep=lambda _: None)
            out = generate_ideas_from_analyses(
                [{"meta": {"url": "https://example.com/1"}, "hook_analysis": {"spoken_hook": "test"}}],
                channel="cosmobite",
                count=2,
                llm=llm,
                root=root,
                save=False,
            )
        self.assertEqual(len(out["ideas"]), 1)
        self.assertEqual(out["ideas"][0]["topic"], "Bootes Void Silence")
        self.assertEqual(out["skipped_duplicates"], ["The Monstrous Black Hole TON 618"])

    def test_prompt_and_markdown_render(self):
        bundle = {
            "platform": "instagram",
            "info": {"url": "https://www.instagram.com/p/DfpHUNFiKke/", "uploader": "davidmadrazo.ia", "duration_seconds": 55},
            "transcript_source": "captions",
            "transcript_text": "[00:00] Mi Claude se despierta todas las madrugadas.",
            "frames": [],
        }
        sys_p, user_p = build_teardown_prompt(bundle, channel="cosmobite", niche="space")
        self.assertIn("STRICT valid JSON", sys_p)
        self.assertIn("Mi Claude se despierta", user_p)
        md = render_markdown_report({
            "channel": "cosmobite",
            "provider": "openrouter",
            "model": "test",
            "channel_fit_score": 82,
            "meta": bundle["info"],
            "hook_analysis": {"spoken_hook": "Mi Claude se despierta"},
            "replication_playbook": ["Open with curiosity gap"],
        })
        self.assertIn("# Viral Teardown:", md)
        self.assertIn("82/100", md)

    def test_per_niche_sources_and_seen_filter(self):
        for ch in ("cosmobite", "mythosbite", "cryptobite"):
            cfg = load_channel_sources(ch)
            self.assertGreaterEqual(len(cfg["sources"]), 5)
            self.assertEqual(cfg["channel"], ch)
        seen = {"seen_ids": {"abc123"}, "seen_urls": {"https://www.youtube.com/shorts/xyz"}}
        self.assertTrue(is_seen({"id": "abc123", "url": "https://example.com"}, seen))
        self.assertTrue(is_seen({"id": "other", "url": "https://www.youtube.com/shorts/xyz"}, seen))
        self.assertFalse(is_seen({"id": "new1", "url": "https://www.youtube.com/shorts/new1"}, seen))

    def test_azure_router_routes_and_enforces_daily_limit(self):
        from autopilot.render import AzureRouter, FreeServiceUnavailable
        from autopilot.state import LocalStore

        captured = {}

        def fake_open(req, timeout=30):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            resp = {"choices": [{"message": {"content": '{"title":"ok"}'}}]}
            return _FakeHTTPResp(json.dumps(resp).encode("utf-8"))

        llm = LLMClient(
            provider="azure",
            model="gpt-5.4-mini",
            api_key="az-key",
            opener=fake_open,
            sleep=lambda _: None,
        )
        llm.endpoint = "https://example.openai.azure.com"

        with tempfile.TemporaryDirectory() as td, LocalStore(td) as store:
            router = AzureRouter(store, llm_client=llm, daily_limit=1)
            raw = router.complete({
                "messages": [{"role": "user", "content": "Write storyboard"}],
                "response_format": {"type": "json_object"},
                "temperature": 0.35,
            })
            parsed = json.loads(raw.decode("utf-8"))
            self.assertEqual(parsed["choices"][0]["message"]["content"], '{"title":"ok"}')
            self.assertIn("116-120 words", captured["body"]["messages"][0]["content"])
            with self.assertRaises(FreeServiceUnavailable):
                router.complete({"messages": [{"role": "user", "content": "Second call"}]})

    def test_viral_topic_provider_refreshes_dedupes_and_persists_queue(self):
        from unittest.mock import patch
        from autopilot.state import LocalStore
        from autopilot.viral import ViralTopicProvider
        from viral_intel import radar

        def fake_scan(channel, **kwargs):
            return {
                "generated_at": "2026-11-27T15:00:00+00:00",
                "total_scanned": 20,
                "skipped_already_seen": 0,
                "outliers": [
                    {"id": "v1", "url": "https://www.youtube.com/shorts/v1", "outlier_score": 6.2, "views": 90000}
                ],
                "errors": [],
            }

        def fake_analyze(url, **kwargs):
            return {
                "meta": {"url": url, "title": "Viral Space Short", "outlier_score": 6.2},
                "channel_fit_score": 92,
                "hook_analysis": {"spoken_hook": "Space has a silent graveyard.", "swipeable_template": "X has a Y."},
            }

        def fake_ideate(analyses, **kwargs):
            return {
                "ideas": [
                    {
                        "topic": "Already Published Black Hole",
                        "title": "Already Published Black Hole",
                        "hook": "Dup hook",
                        "hook_pattern": "Shock",
                        "angle": "Dup",
                        "inspired_by_url": "https://www.youtube.com/shorts/v1",
                        "estimated_viral_score": 95,
                    },
                    {
                        "topic": "Rogue Planet Drifting Alone",
                        "title": "A Planet With No Sun",
                        "hook": "Billions of planets wander in total darkness.",
                        "hook_pattern": "Surprising Statistic",
                        "angle": "Lonely worlds",
                        "inspired_by_url": "https://www.youtube.com/shorts/v1",
                        "estimated_viral_score": 91,
                    },
                    {
                        "topic": "Diamond Rain On Neptune",
                        "title": "Where It Rains Solid Diamonds",
                        "hook": "Neptune crushes carbon into falling diamonds.",
                        "hook_pattern": "Factual Contrast",
                        "angle": "Extreme weather",
                        "inspired_by_url": "https://www.youtube.com/shorts/v1",
                        "estimated_viral_score": 88,
                    },
                ]
            }

        with tempfile.TemporaryDirectory() as td, LocalStore(Path(td) / "store") as store:
            with patch.object(radar, "MASTER_SEEN_FILE", Path(td) / "seen_master.json"), \
                 patch.object(radar, "NICHES_DIR", Path(td) / "niches"):
                provider = ViralTopicProvider(
                    store,
                    Path(td),
                    llm_client=object(),
                    scan_fn=fake_scan,
                    analyze_fn=fake_analyze,
                    ideate_fn=fake_ideate,
                )
                first = provider.next_idea("cosmobite", ["Already Published Black Hole"], job_id="job1")
                self.assertIsNotNone(first)
                self.assertEqual(first["topic"], "Rogue Planet Drifting Alone")
                second = provider.next_idea("cosmobite", ["Already Published Black Hole"], job_id="job2")
                self.assertIsNotNone(second)
                self.assertEqual(second["topic"], "Diamond Rain On Neptune")
                third = provider.next_idea("cosmobite", ["Already Published Black Hole"], job_id="job3")
                self.assertIsNone(third)
                queue = store.get_json("viral_intel/cosmobite/ideas_queue.json", [])
                self.assertEqual(len(queue), 2)
                self.assertTrue(all(item["used"] for item in queue))

    def test_viral_topic_provider_falls_back_cleanly_on_radar_error(self):
        from unittest.mock import patch
        from autopilot.state import LocalStore
        from autopilot.viral import ViralTopicProvider
        from viral_intel import radar

        def failing_scan(channel, **kwargs):
            raise RuntimeError("YouTube rate limit")

        with tempfile.TemporaryDirectory() as td, LocalStore(Path(td) / "store") as store:
            with patch.object(radar, "MASTER_SEEN_FILE", Path(td) / "seen_master.json"), \
                 patch.object(radar, "NICHES_DIR", Path(td) / "niches"):
                provider = ViralTopicProvider(store, Path(td), llm_client=object(), scan_fn=failing_scan)
                self.assertIsNone(provider.next_idea("cosmobite", []))

    def test_run_daily_uses_viral_topic_provider(self):
        from unittest.mock import Mock, patch
        import autopilot_daily
        from autopilot.state import LocalStore

        with tempfile.TemporaryDirectory() as td, LocalStore(Path(td) / "state") as store:
            provider = Mock()
            idx = iter(range(1, 20))
            provider.next_idea.side_effect = lambda ch, titles, job_id=None: {
                "topic": f"Viral Topic {next(idx)}",
                "title": f"Viral Title {idx}",
                "hook": "Hook line",
                "hook_pattern": "Curiosity",
                "angle": "Angle",
            }
            renderer, client = Mock(), Mock()
            seen_topics = []

            def fake_prepare(job, titles):
                seen_topics.append((job.get("topic"), bool(job.get("viral_idea"))))
                return {"topic": job["topic"], "title": job["topic"], "quote": "", "tags": []}

            renderer.prepare.side_effect = fake_prepare
            clip = Path(td) / "v.mp4"
            clip.write_bytes(b"video")
            renderer.render.return_value = clip
            client.scan.return_value = []
            client.upload.side_effect = lambda path, job: job["id"]
            client.get.side_effect = lambda vid: {
                "id": vid,
                "snippet": {"description": f"[autopilot:{vid}]"},
                "status": {
                    "privacyStatus": "private",
                    "uploadStatus": "processed",
                    "publishAt": store.state["jobs"][vid]["publish_at"],
                },
            }
            with patch.object(autopilot_daily, "similar_title", side_effect=lambda a, b: a == b):
                autopilot_daily.run_daily(store, {"cosmobite": client}, renderer, Path(td) / "work", topic_provider=provider)
            self.assertEqual(len(seen_topics), 6)
            self.assertTrue(all(t.startswith("Viral Topic ") and has_idea for t, has_idea in seen_topics))

    def test_run_daily_batch_per_channel_uploads_ten_more_even_after_daily_six(self):
        from unittest.mock import Mock, patch
        import autopilot_daily
        from autopilot.state import LocalStore

        with tempfile.TemporaryDirectory() as td, LocalStore(Path(td) / "state") as store:
            today = autopilot_daily.now_local().date().isoformat()
            for i in range(6):
                store.state["jobs"][f"{i:032x}"] = {
                    "id": f"{i:032x}",
                    "channel": "cryptobite",
                    "status": "uploaded",
                    "confirmed": True,
                    "upload_day": today,
                    "publish_at": f"2099-12-01T{12 + i:02d}:00:00Z",
                }
            store.save()
            counter = iter(range(1, 30))
            renderer, client = Mock(), Mock()
            def fake_prepare(job, titles):
                n = next(counter)
                return {
                    "topic": f"Batch Topic {n}",
                    "title": f"Batch Title {n}",
                    "quote": "",
                    "tags": [],
                }
            renderer.prepare.side_effect = fake_prepare
            clip = Path(td) / "v.mp4"
            clip.write_bytes(b"video")
            renderer.render.return_value = clip
            client.scan.return_value = []
            client.upload.side_effect = lambda path, job: job["id"]
            client.get.side_effect = lambda vid: {
                "id": vid,
                "snippet": {"description": f"[autopilot:{vid}]"},
                "status": {
                    "privacyStatus": "private",
                    "uploadStatus": "processed",
                    "publishAt": store.state["jobs"][vid]["publish_at"],
                },
            }
            with patch.object(autopilot_daily, "similar_title", side_effect=lambda a, b: a == b):
                autopilot_daily.run_daily(
                    store,
                    {"cryptobite": client},
                    renderer,
                    Path(td) / "work",
                    batch_per_channel=10,
                )
            self.assertEqual(client.upload.call_count, 10)


if __name__ == "__main__":
    unittest.main()

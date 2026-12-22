import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import autopilot_daily
from autopilot.render import Renderer
from autopilot.state import LocalStore
from autopilot.viral import ViralTopicProvider


class FlowHookAzureIntegrationTests(unittest.TestCase):
    def test_viral_provider_prioritizes_unused_idea_with_flow_hook_blob(self):
        with tempfile.TemporaryDirectory() as temp, LocalStore(temp) as store:
            store.put_json(
                "viral_intel/cryptobite/ideas_queue.json",
                [
                    {
                        "title": "Higher Score Without Hook",
                        "topic": "Why central banks hold gold",
                        "estimated_viral_score": 9.8,
                        "used": False,
                    },
                    {
                        "title": "Ready Cinematic Hook Idea",
                        "topic": "How Mt Gox vanished overnight",
                        "estimated_viral_score": 8.4,
                        "flow_hook_blob": "hooks/cryptobite/how_mt_gox_vanished_overnight.mp4",
                        "flow_hook_seconds": 7.0,
                        "used": False,
                    },
                ],
            )
            provider = ViralTopicProvider(store, Path(temp))
            picked = provider.next_idea("cryptobite", [], job_id="job123")
            self.assertIsNotNone(picked)
            self.assertEqual(picked["topic"], "How Mt Gox vanished overnight")
            self.assertEqual(picked["flow_hook_blob"], "hooks/cryptobite/how_mt_gox_vanished_overnight.mp4")

    def test_renderer_injects_flow_hook_only_in_scene1_and_cleans_after_confirm(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "src"
            work_root = base / "work"
            state_dir = base / "state"
            outro = source / "channels" / "cryptobite" / "branding" / "outro_subscribe_4s.mp4"
            outro.parent.mkdir(parents=True, exist_ok=True)
            outro.write_bytes(b"\x00" * 60_000)

            hook_src = base / "hook_clip.mp4"
            hook_src.write_bytes(b"\x11" * 120_000)
            hook_key = "hooks/cryptobite/how_mt_gox_vanished_overnight.mp4"

            with LocalStore(state_dir) as store:
                store.put_file(hook_key, hook_src)
                self.assertTrue(store.exists(hook_key))

                job = {
                    "id": "a" * 32,
                    "channel": "cryptobite",
                    "topic": "How Mt Gox vanished overnight",
                    "status": "rendering",
                    "viral_idea": {
                        "topic": "How Mt Gox vanished overnight",
                        "flow_hook_blob": hook_key,
                        "flow_hook_seconds": 7.0,
                    },
                    "storyboard": {"id": "01_" + "a" * 32, "title": "Mt Gox", "scenes": []},
                }

                captured = {}

                async def fake_produce(channel, topic, target_duration=50, do_upload=False, scene1_duration=None):
                    import auto_director_pro

                    s1 = await auto_director_pro.fetch_scene_asset_cascada(1, "pexels_video", "q1", str(work_root), [], topic, channel=channel)
                    s2 = await auto_director_pro.fetch_scene_asset_cascada(2, "pexels_video", "q2", str(work_root), [], topic, channel=channel)
                    captured["scene1"] = s1
                    captured["scene2"] = s2
                    captured["scene1_duration"] = scene1_duration
                    out_mp4 = Path(auto_director_pro.BASE_DIR) / "rendered.mp4"
                    out_mp4.write_bytes(b"\x22" * 20_000)
                    return str(out_mp4)

                async def fake_stock(scene_num, *args, **kwargs):
                    return ("video", f"stock_scene_{scene_num}.mp4", "Stock")

                renderer = Renderer(source, work_root, router=None, store=store)
                with patch("auto_director_pro.produce_short_pro", side_effect=fake_produce), \
                     patch("auto_director_pro.fetch_scene_asset_cascada", side_effect=fake_stock):
                    out_path = renderer.render(job)

                self.assertTrue(out_path.is_file())
                self.assertEqual(captured["scene1"][2], "Google Flow Cinematic Hook")
                self.assertTrue(captured["scene1"][1].endswith("flow_hook.mp4"))
                self.assertEqual(captured["scene2"], ("video", "stock_scene_2.mp4", "Stock"))
                self.assertEqual(captured["scene1_duration"], 7.0)
                self.assertEqual(job["flow_hook_blob"], hook_key)

                # Once confirmed uploaded, clean_confirmed removes the consumed hook from store.
                job.update(status="uploaded", confirmed=True)
                autopilot_daily.clean_confirmed(store, job, work_root)
                self.assertFalse(store.exists(hook_key))

    def test_renderer_falls_back_cleanly_when_no_flow_hook_exists(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "src"
            work_root = base / "work"
            state_dir = base / "state"
            outro = source / "channels" / "cosmobite" / "branding" / "outro_subscribe_4s.mp4"
            outro.parent.mkdir(parents=True, exist_ok=True)
            outro.write_bytes(b"\x00" * 60_000)

            with LocalStore(state_dir) as store:
                job = {
                    "id": "b" * 32,
                    "channel": "cosmobite",
                    "topic": "Inside a magnetar core",
                    "status": "rendering",
                    "storyboard": {"id": "01_" + "b" * 32, "title": "Magnetar", "scenes": []},
                }
                captured = {}

                async def fake_produce(channel, topic, target_duration=50, do_upload=False, scene1_duration=None):
                    import auto_director_pro

                    captured["scene1_duration"] = scene1_duration
                    out_mp4 = Path(auto_director_pro.BASE_DIR) / "rendered.mp4"
                    out_mp4.write_bytes(b"\x22" * 20_000)
                    return str(out_mp4)

                renderer = Renderer(source, work_root, router=None, store=store)
                with patch("auto_director_pro.produce_short_pro", side_effect=fake_produce):
                    renderer.render(job)

                self.assertIsNone(captured["scene1_duration"])
                self.assertNotIn("flow_hook_blob", job)


if __name__ == "__main__":
    unittest.main()

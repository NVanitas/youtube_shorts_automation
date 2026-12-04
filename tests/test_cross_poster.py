"""Facebook/Instagram Reels cross-posting with Meta's HTTP API mocked: no network, nothing posted.

    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

import cross_poster  # noqa: E402

TOKEN = "PAGE-TOKEN-SECRET"
ENV = {"META_PAGE_ID": "111", "META_PAGE_TOKEN": TOKEN, "IG_USER_ID": "222"}
V = cross_poster.GRAPH_VERSION


class FakeResp:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeMeta:
    """Answers like the Graph API; overrides[(method, url_suffix)] = list of responses (or exceptions)."""

    def __init__(self, overrides=None):
        self.calls = []
        self.overrides = {k: list(v) for k, v in (overrides or {}).items()}

    def __call__(self, method, url, headers=None, timeout=None, **kw):
        self.calls.append({"method": method, "url": url, "headers": headers or {}, **kw})
        for (m, suffix), queue in self.overrides.items():
            if m == method and url.endswith(suffix) and queue:
                item = queue.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item
        if url.endswith("/111/video_reels"):
            if (kw.get("json") or {}).get("upload_phase") == "start":
                return FakeResp({"video_id": "fbvid", "upload_url": f"https://rupload.facebook.com/video-upload/{V}/fbvid"})
            return FakeResp({"success": True})
        if url.endswith("/fbvid"):
            return FakeResp({"status": {"video_status": "ready",
                                        "publishing_phase": {"status": "completed", "publish_status": "published"}}})
        if url.endswith("/222/media"):
            return FakeResp({"id": "cont1", "uri": f"https://rupload.facebook.com/ig-api-upload/{V}/cont1"})
        if url.endswith("/cont1"):
            return FakeResp({"status_code": "FINISHED"})
        if url.endswith("/222/media_publish"):
            return FakeResp({"id": "igmedia1"})
        if "rupload.facebook.com" in url:
            return FakeResp({"success": True, "message": "Upload successful."})
        return FakeResp({"error": {"message": f"unexpected call {method} {url}", "code": 100}}, 400)

    def find(self, method, suffix):
        return [c for c in self.calls if c["method"] == method and c["url"].endswith(suffix)]


class CrossPosterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        tmp.write(b"\x00" * 4096)
        tmp.close()
        self.video = tmp.name
        self.addCleanup(os.remove, self.video)
        sleep = mock.patch.object(cross_poster.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def run_post(self, fake, env=ENV, caption="Title #deepsea"):
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(cross_poster.requests, "request", side_effect=fake):
            for key in set(ENV) - set(env):
                os.environ.pop(key, None)
            return cross_poster.post_everywhere(self.video, caption)

    def test_skips_quietly_without_secrets(self):
        fake = FakeMeta()
        self.assertEqual(self.run_post(fake, env={}), {})
        self.assertEqual(fake.calls, [])

    def test_posts_facebook_and_instagram(self):
        fake = FakeMeta()
        result = self.run_post(fake, caption="Big fish\n\n#deepsea #ocean")
        self.assertEqual(result, {"facebook": "fbvid", "instagram": "igmedia1"})

        finish = [c for c in fake.find("POST", "/111/video_reels") if c.get("data")][0]["data"]
        self.assertEqual(finish["upload_phase"], "finish")
        self.assertEqual(finish["video_state"], "PUBLISHED")
        self.assertEqual(finish["description"], "Big fish\n\n#deepsea #ocean")
        self.assertEqual(finish["is_ai_generated"], "true")

        container = fake.find("POST", "/222/media")[0]["data"]
        self.assertEqual((container["media_type"], container["upload_type"]), ("REELS", "resumable"))
        self.assertEqual(fake.find("POST", "/222/media_publish")[0]["data"], {"creation_id": "cont1"})

        uploads = [c for c in fake.calls if "rupload.facebook.com" in c["url"]]
        self.assertEqual(len(uploads), 2)
        for up in uploads:
            self.assertEqual(up["headers"]["Authorization"], f"OAuth {TOKEN}")
            self.assertEqual(up["headers"]["offset"], "0")
            self.assertEqual(up["headers"]["file_size"], "4096")
            self.assertEqual(len(up["data"]), 4096)

    def test_token_never_in_urls_or_query(self):
        fake = FakeMeta()
        self.run_post(fake)
        for call in fake.calls:
            self.assertNotIn(TOKEN, call["url"])
            self.assertNotIn(TOKEN, json.dumps(call.get("params") or {}))
            self.assertIn(TOKEN, call["headers"]["Authorization"])

    def test_errors_are_contained_per_platform(self):
        fake = FakeMeta({("POST", "/111/video_reels"): [
            FakeResp({"error": {"message": "Error validating access token", "code": 190}}, 400)]})
        with mock.patch("builtins.print") as printed:
            result = self.run_post(fake)
        self.assertEqual(result, {"facebook": None, "instagram": "igmedia1"})
        output = " ".join(str(a) for c in printed.call_args_list for a in c.args)
        self.assertIn("redo step 5", output)
        self.assertNotIn(TOKEN, output)

    def test_network_error_never_raises(self):
        fake = FakeMeta({("POST", "/111/video_reels"): [requests.ConnectionError("offline")],
                         ("POST", "/222/media"): [requests.Timeout("slow")]})
        self.assertEqual(self.run_post(fake), {"facebook": None, "instagram": None})

    def test_instagram_waits_for_processing(self):
        fake = FakeMeta({("GET", "/cont1"): [FakeResp({"status_code": "IN_PROGRESS"}),
                                             FakeResp({"status_code": "IN_PROGRESS"})]})
        self.assertEqual(self.run_post(fake)["instagram"], "igmedia1")
        self.assertEqual(len(fake.find("GET", "/cont1")), 3)

    def test_instagram_container_error_is_not_published(self):
        fake = FakeMeta({("GET", "/cont1"): [FakeResp({"status_code": "ERROR", "status": "Error: bad video"})]})
        self.assertIsNone(self.run_post(fake)["instagram"])
        self.assertEqual(fake.find("POST", "/222/media_publish"), [])

    def test_instagram_gives_up_after_poll_limit(self):
        fake = FakeMeta({("GET", "/cont1"): [FakeResp({"status_code": "IN_PROGRESS"})] * 100})
        self.assertIsNone(self.run_post(fake)["instagram"])
        self.assertEqual(fake.find("POST", "/222/media_publish"), [])

    def test_facebook_processing_error_reported(self):
        fake = FakeMeta({("GET", "/fbvid"): [FakeResp({"status": {
            "video_status": "processing",
            "processing_phase": {"status": "error", "error": {"message": "Resolution too low"}}}})]})
        self.assertIsNone(self.run_post(fake)["facebook"])

    def test_upload_retried_once(self):
        fake = FakeMeta({("POST", "/fbvid"): [requests.ConnectionError("reset")]})
        self.assertEqual(self.run_post(fake)["facebook"], "fbvid")
        self.assertEqual(len([c for c in fake.calls if c["url"].endswith("/video-upload/" + V + "/fbvid")]), 2)

    def test_instagram_only(self):
        fake = FakeMeta()
        env = {"META_PAGE_TOKEN": TOKEN, "IG_USER_ID": "222"}
        self.assertEqual(self.run_post(fake, env=env), {"instagram": "igmedia1"})

    def test_ai_label_can_be_turned_off(self):
        fake = FakeMeta()
        self.run_post(fake, env={**ENV, "META_AI_LABEL": "0"})
        self.assertNotIn("is_ai_generated", fake.find("POST", "/222/media")[0]["data"])

    def test_instagram_caption_limits(self):
        caption = "Title " + " ".join(f"#tag{i}" for i in range(40)) + " " + "x" * 3000
        trimmed = cross_poster.instagram_caption(caption)
        self.assertLessEqual(len(trimmed), cross_poster.IG_CAPTION_MAX)
        self.assertEqual(trimmed.count("#"), 30)


class MainIntegrationTest(unittest.TestCase):
    """main.social_caption / record_upload, against a temporary copy of the history file."""

    @classmethod
    def setUpClass(cls):
        try:
            import script_generator
            import main
        except Exception as e:  # heavy media deps missing on this machine
            raise unittest.SkipTest(f"main.py not importable here: {e}")
        cls.main, cls.sg = main, script_generator

    def test_caption_has_title_follow_line_and_unique_hashtags(self):
        caption = self.main.social_caption({"title": "This Fish Glows", "subjects": ["Anglerfish (deep)", "Ocean"]})
        self.assertTrue(caption.startswith("This Fish Glows\n\n"))
        self.assertIn("Follow", caption)
        tags = [w for w in caption.split() if w.startswith("#")]
        self.assertEqual(len(tags), len(set(tags)))
        self.assertIn("#anglerfish", tags)

    def test_record_upload_stores_crosspost_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = Path(tmp) / "history.json"
            history.write_text("{}", encoding="utf-8")
            with mock.patch.object(self.sg, "HISTORY_FILE", history):
                self.main.record_upload("https://youtube.com/shorts/ABC", {"title": "T"}, {"voice": "kid"},
                                        {"facebook": "fb1", "instagram": None})
                saved = self.sg.load_history()
        self.assertEqual(saved["uploads"][-1]["crosspost"], {"facebook": "fb1", "instagram": None})
        self.assertEqual(saved["video_meta"]["ABC"]["crosspost"]["facebook"], "fb1")

    def test_crosspost_short_never_raises(self):
        with mock.patch("cross_poster.post_everywhere", side_effect=RuntimeError("boom")):
            self.assertEqual(self.main.crosspost_short("x.mp4", "c"), {})


if __name__ == "__main__":
    unittest.main()

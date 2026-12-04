import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.metadata_generator import MetadataGenerationError, MetadataGenerator
from core.ollama_client import OllamaClient, OllamaError
from core.youtube_client import YouTubeClient, YouTubeUploadError
from database.db import JobDatabase


class TestMetadataAndYouTube(unittest.TestCase):
    def test_metadata_generation_valid_and_invalid(self):
        client = MagicMock(spec=OllamaClient)
        cfg = {"ollama": {"metadata_model": "qwen3.5:4b", "request_timeout_seconds": 600, "num_ctx": 8192}}
        gen = MetadataGenerator(client, cfg)

        valid = {
            "title_options": ["Title 1", "Title 2", "Title 3"],
            "recommended_title": "Title 1",
            "description": "Wood carving showcase.",
            "hashtags": ["#shorts", "#woodcarving"],
            "tags": ["wood carving", "shorts"],
            "suggested_category": "22",
            "pinned_comment": "Which part did you like most?",
        }
        client.chat.return_value = json.dumps(valid)
        res = gen.generate_metadata("clip.mp4", 10.0, "1080x1920", user_topic="wood carving")
        self.assertEqual(res["recommended_title"], "Title 1")
        self.assertEqual(client.chat.call_args.kwargs.get("response_format"), "json")
        self.assertEqual(client.chat.call_args.kwargs.get("think"), False)

        # Malformed JSON
        client.chat.return_value = "{bad json"
        with self.assertRaises(MetadataGenerationError):
            gen.generate_metadata("clip.mp4", 10.0, "1080x1920")

        # Ollama unavailable
        client.chat.side_effect = OllamaError("connection refused")
        with self.assertRaises(MetadataGenerationError):
            gen.generate_metadata("clip.mp4", 10.0, "1080x1920")

    def test_metadata_sqlite_persistence_and_youtube_disconnect(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            db = JobDatabase(t / "autouploader.sqlite3")
            vid = t / "clip.mp4"
            vid.write_bytes(b"mp4")
            db.add_video(vid, "hash1")
            jid = db.list_jobs()[0]["id"]
            db.update_upload_metadata(
                jid, "My Title", "My Desc", "#shorts", "public", tags="tag1, tag2", category_id="22", user_topic="topic"
            )
            job = db.get_job(jid)
            self.assertEqual(job["title"], "My Title")
            self.assertEqual(job["tags"], "tag1, tag2")

            tok = t / "youtube_token.json"
            tok.write_text("{}", encoding="utf-8")
            yt = YouTubeClient(t / "client_secrets.json", tok)
            self.assertTrue(yt.is_authenticated())
            self.assertTrue(yt.disconnect())
            self.assertFalse(yt.is_authenticated())
            with self.assertRaises(YouTubeUploadError):
                yt.get_channel_info()


if __name__ == "__main__":
    unittest.main()

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.youtube_client import YouTubeClient, YouTubeUploadError


class TestYouTubeOAuth(unittest.TestCase):
    def test_missing_and_invalid_client_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            yt = YouTubeClient(t / "client_secrets.json")
            with self.assertRaises(YouTubeUploadError):
                yt.validate_client_secrets()

            (t / "client_secrets.json").write_text("{bad", encoding="utf-8")
            with self.assertRaises(YouTubeUploadError):
                yt.validate_client_secrets()

            (t / "client_secrets.json").write_text(json.dumps({"installed": {"client_id": "x"}}), encoding="utf-8")
            with self.assertRaises(YouTubeUploadError):
                yt.validate_client_secrets()

            (t / "client_secrets.json").write_text(
                json.dumps({"installed": {"client_id": "x", "client_secret": "y"}}), encoding="utf-8"
            )
            self.assertIn("installed", yt.validate_client_secrets())

    def test_keyring_storage_failure_and_disconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            yt = YouTubeClient(Path(tmp) / "client_secrets.json")
            fake_kr = MagicMock()
            fake_kr.set_password.side_effect = RuntimeError("Credential Manager locked")
            with patch("core.youtube_client._get_keyring", return_value=fake_kr):
                with self.assertRaises(YouTubeUploadError):
                    yt._save_token_json("{}")

            fake_kr2 = MagicMock()
            fake_kr2.get_password.return_value = '{"token": "abc"}'
            with patch("core.youtube_client._get_keyring", return_value=fake_kr2):
                self.assertTrue(yt.is_authenticated())
                self.assertTrue(yt.disconnect())
                fake_kr2.delete_password.assert_called_once()

    def test_upload_video_uses_keyring_without_token_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            vid = t / "v.mp4"
            vid.write_bytes(b"mp4")
            yt = YouTubeClient(t / "client_secrets.json", token_path=None)
            fake_kr = MagicMock()
            fake_kr.get_password.return_value = None
            with patch("core.youtube_client._get_keyring", return_value=fake_kr), \
                 patch.dict(sys.modules, {
                     "google": MagicMock(),
                     "google.auth": MagicMock(),
                     "google.auth.transport": MagicMock(),
                     "google.auth.transport.requests": MagicMock(),
                     "google.oauth2": MagicMock(),
                     "google.oauth2.credentials": MagicMock(),
                     "googleapiclient": MagicMock(),
                     "googleapiclient.discovery": MagicMock(),
                     "googleapiclient.http": MagicMock(),
                 }):
                with self.assertRaises(YouTubeUploadError) as ctx:
                    yt.upload_video(vid, "Title", "Desc")
                self.assertIn("not connected", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()

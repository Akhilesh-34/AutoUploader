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

    def test_validate_upload_target_and_watermark_overwrite_protection(self):
        from app.videos_ui import validate_upload_target
        from core.watermark_processor import WatermarkError, apply_watermark

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # 1. Failed/non-PROCESSED status rejected
            with self.assertRaises(YouTubeUploadError):
                validate_upload_target({"processing_status": "NEW", "final_path": None})
            # 2. Missing final_path rejected
            with self.assertRaises(YouTubeUploadError):
                validate_upload_target({"processing_status": "PROCESSED", "final_path": ""})
            # 3. Missing file on disk rejected
            with self.assertRaises(YouTubeUploadError):
                validate_upload_target({"processing_status": "PROCESSED", "final_path": str(t / "missing.mp4")})

            # 4. Watermark overwrite=False protects existing output
            src = t / "clip.mp4"
            wm = t / "logo.png"
            out_dir = t / "final"
            out_dir.mkdir()
            src.write_bytes(b"src")
            wm.write_bytes(b"png")
            (out_dir / "clip_watermarked.mp4").write_bytes(b"existing")
            with patch("core.watermark_processor.resolve_ffmpeg", return_value="ffmpeg"), \
                 patch("core.watermark_processor.probe_media", return_value={"resolution": "320x240"}):
                with self.assertRaises(WatermarkError) as ctx:
                    apply_watermark(src, wm, out_dir, overwrite=False)
                self.assertIn("already exists", str(ctx.exception).lower())

    def test_mocked_successful_upload_with_keyring(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            vid = t / "final.mp4"
            vid.write_bytes(b"mp4data")
            yt = YouTubeClient(t / "client_secrets.json", token_path=None)

            fake_kr = MagicMock()
            fake_kr.get_password.return_value = json.dumps({"token": "tok", "refresh_token": "ref"})
            fake_creds = MagicMock(valid=True)
            fake_oauth2 = MagicMock()
            fake_oauth2.credentials.Credentials.from_authorized_user_info.return_value = fake_creds

            fake_insert_req = MagicMock()
            fake_insert_req.next_chunk.return_value = (
                None,
                {"id": "yt_vid_999", "status": {"privacyStatus": "public"}},
            )
            fake_yt_service = MagicMock()
            fake_yt_service.videos.return_value.insert.return_value = fake_insert_req
            fake_discovery = MagicMock()
            fake_discovery.build.return_value = fake_yt_service

            with patch("core.youtube_client._get_keyring", return_value=fake_kr), \
                 patch.dict(sys.modules, {
                     "google": MagicMock(),
                     "google.auth": MagicMock(),
                     "google.auth.transport": MagicMock(),
                     "google.auth.transport.requests": MagicMock(),
                     "google.oauth2": fake_oauth2,
                     "google.oauth2.credentials": fake_oauth2.credentials,
                     "googleapiclient": MagicMock(),
                     "googleapiclient.discovery": fake_discovery,
                     "googleapiclient.http": MagicMock(),
                 }):
                res = yt.upload_video(
                    vid,
                    title="My Short",
                    description="Desc",
                    hashtags="#shorts",
                    tags=["wood", "craft"],
                    category_id="22",
                )
                self.assertEqual(res["video_id"], "yt_vid_999")
                self.assertTrue(res["verified"])
                insert_kwargs = fake_yt_service.videos.return_value.insert.call_args.kwargs
                self.assertEqual(insert_kwargs["body"]["snippet"]["title"], "My Short")
                self.assertEqual(insert_kwargs["body"]["snippet"]["tags"], ["wood", "craft"])
                self.assertEqual(insert_kwargs["body"]["snippet"]["categoryId"], "22")


if __name__ == "__main__":
    unittest.main()

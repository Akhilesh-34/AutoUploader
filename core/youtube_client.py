import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.logger import get_logger

logger = get_logger("autouploader.youtube")


class YouTubeUploadError(Exception):
    """Raised when YouTube OAuth or upload verification fails."""


class YouTubeClient:
    """YouTube Data API v3 OAuth + upload/schedule client."""

    SCOPES = [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.readonly",
    ]

    def __init__(self, client_secrets_path: Path, token_path: Path):
        self.client_secrets_path = Path(client_secrets_path)
        self.token_path = Path(token_path)

    def is_authenticated(self) -> bool:
        return self.token_path.is_file()

    def disconnect(self) -> bool:
        """Remove stored OAuth token to disconnect the YouTube account."""
        if self.token_path.is_file():
            self.token_path.unlink()
            return True
        return False

    def get_channel_info(self) -> Dict[str, Any]:
        """Retrieve authenticated YouTube channel name, ID, and thumbnail."""
        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing YouTube API packages. Install `google-api-python-client` and `google-auth-oauthlib`."
            ) from exc

        if not self.token_path.is_file():
            raise YouTubeUploadError("YouTube account is not connected.")

        creds = Credentials.from_authorized_user_file(str(self.token_path), self.SCOPES)
        youtube = build("youtube", "v3", credentials=creds)
        resp = youtube.channels().list(part="snippet", mine=True).execute()
        items = resp.get("items") or []
        if not items:
            raise YouTubeUploadError("No YouTube channel found for the authenticated account.")
        ch = items[0]
        snippet = ch.get("snippet") or {}
        thumbs = snippet.get("thumbnails") or {}
        thumb_url = (thumbs.get("default") or {}).get("url")
        return {
            "channel_id": ch.get("id"),
            "channel_name": snippet.get("title"),
            "thumbnail_url": thumb_url,
        }

    def authenticate(self) -> bool:
        """Run OAuth 2.0 installed-app flow and save token securely."""
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing YouTube API packages. Install `google-api-python-client` and `google-auth-oauthlib`."
            ) from exc

        creds = None
        if self.token_path.is_file():
            creds = Credentials.from_authorized_user_file(str(self.token_path), self.SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not self.client_secrets_path.is_file():
                    raise YouTubeUploadError(
                        f"OAuth client_secrets.json not found at {self.client_secrets_path}"
                    )
                flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secrets_path), self.SCOPES)
                creds = flow.run_local_server(port=0)
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(creds.to_json(), encoding="utf-8")
        return True

    def upload_video(
        self,
        video_path: Path,
        title: str,
        description: str,
        hashtags: str = "",
        tags: Optional[List[str]] = None,
        visibility: str = "public",
        category_id: str = "22",
        made_for_kids: bool = False,
        notify_subscribers: bool = True,
        publish_at: Optional[str] = None,
        progress_cb=None,
    ) -> Dict[str, Any]:
        """Upload video to YouTube and verify returned video ID and status."""
        path = Path(video_path)
        if not path.is_file():
            raise YouTubeUploadError(f"Video file not found: {path}")

        if publish_at:
            try:
                dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
                if dt <= datetime.now(timezone.utc):
                    raise YouTubeUploadError("Scheduled publish time must be in the future.")
            except ValueError as exc:
                raise YouTubeUploadError(f"Invalid scheduled publish time: {publish_at}") from exc

        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing YouTube API packages. Install `google-api-python-client` and `google-auth-oauthlib`."
            ) from exc

        if not self.token_path.is_file():
            raise YouTubeUploadError("YouTube account is not connected. Connect in Settings first.")

        creds = Credentials.from_authorized_user_file(str(self.token_path), self.SCOPES)
        youtube = build("youtube", "v3", credentials=creds)

        full_desc = f"{description.strip()}\n\n{hashtags.strip()}".strip()
        status_body: Dict[str, Any] = {
            "privacyStatus": "private" if publish_at else visibility,
            "selfDeclaredMadeForKids": bool(made_for_kids),
        }
        if publish_at:
            status_body["publishAt"] = publish_at

        body = {
            "snippet": {
                "title": title.strip() or path.stem,
                "description": full_desc,
                "categoryId": category_id,
                "tags": [t.strip() for t in (tags or []) if t.strip()],
            },
            "status": status_body,
        }

        media = MediaFileUpload(str(path), chunksize=4 * 1024 * 1024, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
            notifySubscribers=bool(notify_subscribers),
        )

        response = None
        retries = 0
        while response is None:
            try:
                status, response = request.next_chunk()
                retries = 0
                if status and progress_cb:
                    progress_cb(int(status.progress() * 100))
            except Exception as exc:
                retries += 1
                if retries > 3:
                    raise YouTubeUploadError(f"Upload failed after retries: {exc}") from exc
                time.sleep(min(2 ** retries, 8))

        video_id = (response or {}).get("id")
        if not video_id:
            raise YouTubeUploadError("YouTube API did not return a video ID.")

        ret_status = (response or {}).get("status") or {}
        if publish_at and not ret_status.get("publishAt"):
            raise YouTubeUploadError("YouTube did not confirm the scheduled publishAt timestamp.")

        return {
            "video_id": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "privacy_status": ret_status.get("privacyStatus"),
            "publish_at": ret_status.get("publishAt"),
            "verified": True,
        }
